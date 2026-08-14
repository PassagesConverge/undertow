// Undertow per-app audio capture helper (Windows).
//
// Built as a DLL (undertow-audio-helper.dll) and loaded in-process by gui_app.py via
// ctypes, rather than run as a separate helper.exe -- this keeps Undertow as a single
// process/audio session so Windows Volume Mixer doesn't list a second, unrelated-looking
// entry next to it. Exported C ABI (see the `extern "C"` block near the bottom):
//
//   char* UndertowListApps(void)
//       -> malloc'd UTF-8 JSON: {"apps":[{"id","name"}, ...]}. Free with UndertowFreeString.
//   void  UndertowFreeString(char* s)
//       -> frees a string returned by this DLL.
//   void* UndertowStartCapture(unsigned long pid, char** errorOut)
//       -> starts process-loopback capture (pid + its child process tree) of raw
//          f32le/48000/stereo PCM. On success returns an opaque handle. On failure returns
//          NULL and, if errorOut is non-NULL, fills it with a malloc'd UTF-8 JSON error
//          string ({"error":"..."}) -- same error codes the old CLI wrote to stderr
//          (activate_failed, app_not_found, initialize_failed, etc.) -- free with
//          UndertowFreeString.
//   int   UndertowReadCapture(void* handle, unsigned char* buf, int bufSize)
//       -> blocks until at least one byte of PCM is available (or the stream stops),
//          copies up to bufSize bytes into buf, returns the byte count, or 0 once the
//          stream has been stopped (maps directly to Python's EOF/b"").
//   void  UndertowStopCapture(void* handle)
//       -> stops capture, unblocks any in-progress UndertowReadCapture, and releases the
//          handle. Call exactly once per handle returned by UndertowStartCapture.
//
// Requires Windows 10 build 19041 (2004) or later -- that's when WASAPI process-loopback
// capture (ActivateAudioInterfaceAsync + VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK) shipped.
// Unlike the mac helper, there's no OS permission prompt gating this: no TCC/Screen
// Recording equivalent exists for process-loopback audio on Windows.
//
// This is the Windows analog of native/mac/AudioCapture.swift (ScreenCaptureKit there,
// WASAPI process loopback here; the mac side still runs as its own helper process). Uses
// Microsoft::WRL (part of the Windows SDK) for the one piece of COM plumbing that actually
// needs it (see ActivationHandler below), but otherwise stays dependency-free (no WIL, no
// Media Foundation) -- see native/windows/build.ps1 for how it's compiled.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <objbase.h>
#include <wrl/client.h>
#include <wrl/implements.h>
#include <wrl/ftm.h>  // FtmBase -- part of the Windows SDK itself, not a WIL/NuGet dependency
#include <mmreg.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <winver.h>

#include <atomic>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwctype>
#include <deque>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <vector>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "mmdevapi.lib")
#pragma comment(lib, "uuid.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "version.lib")

using Microsoft::WRL::ClassicCom;
using Microsoft::WRL::ComPtr;
using Microsoft::WRL::FtmBase;
using Microsoft::WRL::Make;
using Microsoft::WRL::RuntimeClass;
using Microsoft::WRL::RuntimeClassFlags;

namespace {

// ~0.5s of f32le/48000/stereo audio. Bounds memory if UndertowReadCapture's caller stalls;
// the producer (captureLoop) blocks once this is full rather than growing unbounded, the
// same backpressure an OS pipe gave the old subprocess/stdout design.
constexpr size_t kRingCapacityBytes = 192000;

char* dupString(const std::string& s) {
    char* out = static_cast<char*>(malloc(s.size() + 1));
    if (!out) return nullptr;
    memcpy(out, s.c_str(), s.size() + 1);
    return out;
}

std::string errorJson(const std::string& code, HRESULT hr = S_OK) {
    std::string json = "{\"error\":\"" + code;
    if (hr != S_OK) {
        char buf[24];
        snprintf(buf, sizeof(buf), " (hr=0x%08lX)", static_cast<unsigned long>(hr));
        json += buf;
    }
    json += "\"}";
    return json;
}

std::string wideToUtf8(const std::wstring& w) {
    if (w.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string out(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), &out[0], size, nullptr, nullptr);
    return out;
}

std::string jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    return out;
}

std::wstring toLowerCopy(std::wstring s) {
    for (auto& c : s) c = static_cast<wchar_t>(towlower(c));
    return s;
}

// Shell/system processes that pass the "visible top-level window" filter below but are
// never realistic audio sources. There's no WASAPI/Win32 signal for "is this app
// currently making sound" short of an active audio session, so -- same rationale as the
// denylist in AudioCapture.swift -- this is hand-maintained rather than derived from API
// metadata.
const std::set<std::wstring>& nonAudioProcessDenylist() {
    static const std::set<std::wstring> denylist = {
        L"explorer", L"searchhost", L"startmenuexperiencehost", L"shellexperiencehost",
        L"textinputhost", L"applicationframehost", L"systemsettings", L"lockapp",
        L"widgets", L"peopleexperiencehost", L"systemsettingsbroker",
    };
    return denylist;
}

// Reads the exe's FileDescription from its version-info resource -- e.g. "Fantasy+" for a
// process whose binary is named solution_starter.exe. This is the same friendly name
// Windows itself shows for the process in Task Manager/Volume Mixer, so it's what most
// installed apps embed. Returns empty if the exe has no version resource or no
// FileDescription string (common for dev builds/scripts), in which case the caller falls
// back to the exe's base file name.
std::wstring getFileDescription(const std::wstring& exePath) {
    DWORD handle = 0;
    DWORD size = GetFileVersionInfoSizeW(exePath.c_str(), &handle);
    if (size == 0) return L"";

    std::vector<BYTE> data(size);
    if (!GetFileVersionInfoW(exePath.c_str(), handle, size, data.data())) return L"";

    struct LangAndCodePage { WORD language; WORD codePage; };
    LangAndCodePage* translations = nullptr;
    UINT translationsBytes = 0;
    if (!VerQueryValueW(data.data(), L"\\VarFileInfo\\Translation",
                         reinterpret_cast<LPVOID*>(&translations), &translationsBytes) ||
        translationsBytes < sizeof(LangAndCodePage)) {
        return L"";
    }

    wchar_t subBlock[64];
    swprintf_s(subBlock, L"\\StringFileInfo\\%04x%04x\\FileDescription",
               translations[0].language, translations[0].codePage);

    LPVOID value = nullptr;
    UINT valueChars = 0;
    if (!VerQueryValueW(data.data(), subBlock, &value, &valueChars) || valueChars == 0) {
        return L"";
    }

    std::wstring desc(static_cast<wchar_t*>(value), valueChars);
    while (!desc.empty() && (desc.back() == L'\0' || iswspace(desc.back()))) desc.pop_back();
    return desc;
}

struct AppEntry {
    DWORD pid;
    std::wstring name;
};

BOOL CALLBACK enumWindowsProc(HWND hwnd, LPARAM lParam) {
    auto* results = reinterpret_cast<std::vector<AppEntry>*>(lParam);

    if (!IsWindowVisible(hwnd)) return TRUE;
    if (GetWindow(hwnd, GW_OWNER) != nullptr) return TRUE;  // skip owned windows (dialogs, tooltips, etc.)
    if (GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW) return TRUE;

    int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) return TRUE;
    std::vector<wchar_t> buf(static_cast<size_t>(len) + 1);
    int copied = GetWindowTextW(hwnd, buf.data(), len + 1);
    if (copied <= 0) return TRUE;
    std::wstring windowTitle(buf.data(), copied);

    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (pid == 0) return TRUE;

    for (const auto& entry : *results) {
        if (entry.pid == pid) return TRUE;  // already have a window for this process
    }

    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return TRUE;

    wchar_t exePath[MAX_PATH];
    DWORD pathSize = MAX_PATH;
    std::wstring name;
    if (QueryFullProcessImageNameW(process, 0, exePath, &pathSize)) {
        std::wstring path(exePath, pathSize);
        std::wstring desc = getFileDescription(path);
        // A version resource left at its scaffolding default (e.g. "solution_starter",
        // mirroring some app template's project/package name) isn't a real display name --
        // legitimate FileDescription strings don't contain underscores. In that case the
        // window's title is a better bet (it's what the taskbar/volume mixer end up
        // showing for such apps too); a window title always exists here, since the
        // GetWindowTextLengthW check above already filtered out windows without one.
        bool looksLikeIdentifier = desc.find(L'_') != std::wstring::npos;
        if (!desc.empty() && !looksLikeIdentifier) {
            name = desc;
        } else if (looksLikeIdentifier) {
            name = windowTitle;
        } else {
            size_t slash = path.find_last_of(L"\\/");
            std::wstring base = (slash == std::wstring::npos) ? path : path.substr(slash + 1);
            size_t dot = base.find_last_of(L'.');
            name = (dot == std::wstring::npos) ? base : base.substr(0, dot);
        }
    }
    CloseHandle(process);

    if (name.empty()) return TRUE;
    if (nonAudioProcessDenylist().count(toLowerCopy(name))) return TRUE;

    results->push_back({pid, name});
    return TRUE;
}

std::string buildAppsJson() {
    std::vector<AppEntry> apps;
    EnumWindows(enumWindowsProc, reinterpret_cast<LPARAM>(&apps));

    std::string json = "{\"apps\":[";
    for (size_t i = 0; i < apps.size(); ++i) {
        if (i) json += ",";
        json += "{\"id\":\"" + std::to_string(apps[i].pid) + "\",\"name\":\"" +
                 jsonEscape(wideToUtf8(apps[i].name)) + "\"}";
    }
    json += "]}";
    return json;
}

// IActivateAudioInterfaceCompletionHandler implementation, built on Microsoft::WRL
// (RuntimeClass + FtmBase) rather than a hand-rolled IUnknown -- ships as part of the
// Windows SDK itself (<wrl/*.h>, no WIL/NuGet dependency needed), and is the exact
// mechanism both Microsoft's own official sample and real shipped implementations (e.g.
// OBS's win-capture-audio plugin) use here. FtmBase matters because
// ActivateAudioInterfaceAsync's completion callback can fire on a different COM
// apartment/thread than the one that created this handler; without free-threaded
// marshaling support the call fails immediately with E_ILLEGAL_METHOD_CALL (0x8000000E).
// A hand-rolled IMarshal aggregation (CoCreateFreeThreadedMarshaler) was tried first and
// still hit the same error, so this defers to the proven WRL/FtmBase implementation
// instead of a second-guessed reimplementation of it.
class ActivationHandler
    : public RuntimeClass<RuntimeClassFlags<ClassicCom>, FtmBase, IActivateAudioInterfaceCompletionHandler> {
public:
    ActivationHandler() {
        completionEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    }

    ~ActivationHandler() {
        if (completionEvent) CloseHandle(completionEvent);
    }

    HANDLE completionEvent;

    // IActivateAudioInterfaceCompletionHandler
    HRESULT STDMETHODCALLTYPE ActivateCompleted(IActivateAudioInterfaceAsyncOperation*) override {
        SetEvent(completionEvent);
        return S_OK;
    }
};

// Owns everything a capture session needs after UndertowStartCapture hands it off to a
// background worker thread: the WASAPI interfaces, the two sync events, and a bounded ring
// buffer that decouples WASAPI's ~10ms delivery cadence from however fast/slow
// UndertowReadCapture's caller drains it.
struct CaptureHandle {
    IAudioClient* audioClient = nullptr;
    IAudioCaptureClient* captureClient = nullptr;
    HANDLE sampleEvent = nullptr;
    HANDLE stopEvent = nullptr;
    WAVEFORMATEX wfx{};
    std::thread worker;

    std::mutex bufMutex;
    std::condition_variable bufCv;
    std::deque<unsigned char> ring;
    std::atomic<bool> stopped{false};
};

// Blocks until there's room for `len` bytes (or a stop is requested), then appends. Called
// only from captureLoop's worker thread.
void pushToRing(CaptureHandle* handle, const BYTE* data, size_t len) {
    if (len > kRingCapacityBytes) len = kRingCapacityBytes;  // guard against a pathological oversized packet

    std::unique_lock<std::mutex> lock(handle->bufMutex);
    handle->bufCv.wait(lock, [&] {
        return handle->stopped.load() || handle->ring.size() + len <= kRingCapacityBytes;
    });
    if (handle->stopped.load()) return;
    handle->ring.insert(handle->ring.end(), data, data + len);
    lock.unlock();
    handle->bufCv.notify_all();
}

// Runs on its own thread for the lifetime of a capture session. `mtaJoinedEvent` lets
// UndertowStartCapture's setup thread wait for this thread to join the MTA before it calls
// its own CoUninitialize -- without that handoff there'd be a window where no thread is a
// member of the MTA, and per COM's apartment rules that's when the MTA (and anything that
// depends on it staying alive) could be torn down out from under the audioClient/
// captureClient pointers this thread is about to start using.
void captureLoop(CaptureHandle* handle, HANDLE mtaJoinedEvent) {
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (mtaJoinedEvent) SetEvent(mtaJoinedEvent);

    HANDLE waitHandles[2] = {handle->sampleEvent, handle->stopEvent};
    std::vector<BYTE> silence;

    while (!handle->stopped.load()) {
        DWORD waitResult = WaitForMultipleObjects(2, waitHandles, FALSE, 2000);
        if (waitResult == WAIT_OBJECT_0 + 1) break;  // stopEvent
        if (waitResult != WAIT_OBJECT_0) continue;   // timeout; loop back and re-check stopped

        UINT32 framesAvailable = 0;
        while (SUCCEEDED(handle->captureClient->GetNextPacketSize(&framesAvailable)) && framesAvailable > 0) {
            BYTE* data = nullptr;
            DWORD flags = 0;
            HRESULT hrBuf = handle->captureClient->GetBuffer(&data, &framesAvailable, &flags, nullptr, nullptr);
            if (FAILED(hrBuf)) break;

            DWORD bytesAvail = framesAvailable * handle->wfx.nBlockAlign;
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                // The data pointer isn't guaranteed valid when this flag is set -- push
                // explicit zeros instead so downstream timing stays continuous.
                if (silence.size() < bytesAvail) silence.resize(bytesAvail, 0);
                pushToRing(handle, silence.data(), bytesAvail);
            } else {
                pushToRing(handle, data, bytesAvail);
            }
            handle->captureClient->ReleaseBuffer(framesAvailable);

            if (handle->stopped.load()) break;
        }
    }

    handle->audioClient->Stop();
    handle->captureClient->Release();
    handle->audioClient->Release();
    if (SUCCEEDED(hr)) CoUninitialize();

    handle->stopped.store(true);
    handle->bufCv.notify_all();  // wake any UndertowReadCapture blocked waiting for data
}

}  // namespace

extern "C" {

__declspec(dllexport) char* UndertowListApps() {
    return dupString(buildAppsJson());
}

__declspec(dllexport) void UndertowFreeString(char* s) {
    free(s);
}

__declspec(dllexport) void* UndertowStartCapture(unsigned long pidValue, char** errorOut) {
    if (errorOut) *errorOut = nullptr;
    DWORD pid = static_cast<DWORD>(pidValue);

    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("com_init_failed", hr));
        return nullptr;
    }

    ComPtr<ActivationHandler> handler = Make<ActivationHandler>();
    if (!handler || !handler->completionEvent) {
        if (errorOut) *errorOut = dupString(errorJson(!handler ? "alloc_failed" : "event_create_failed"));
        CoUninitialize();
        return nullptr;
    }

    AUDIOCLIENT_ACTIVATION_PARAMS params = {};
    params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
    params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;
    params.ProcessLoopbackParams.TargetProcessId = pid;

    PROPVARIANT activateParams = {};
    activateParams.vt = VT_BLOB;
    activateParams.blob.cbSize = sizeof(params);
    activateParams.blob.pBlobData = reinterpret_cast<BYTE*>(&params);

    IActivateAudioInterfaceAsyncOperation* asyncOp = nullptr;
    hr = ActivateAudioInterfaceAsync(
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, __uuidof(IAudioClient), &activateParams, handler.Get(), &asyncOp);
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("activate_failed", hr));
        CoUninitialize();
        return nullptr;
    }

    WaitForSingleObject(handler->completionEvent, INFINITE);

    HRESULT activateResult = E_FAIL;
    IUnknown* audioInterface = nullptr;
    hr = asyncOp->GetActivateResult(&activateResult, &audioInterface);
    if (asyncOp) asyncOp->Release();

    if (FAILED(hr) || FAILED(activateResult) || !audioInterface) {
        if (errorOut) *errorOut = dupString(errorJson("app_not_found", FAILED(hr) ? hr : activateResult));
        if (audioInterface) audioInterface->Release();
        CoUninitialize();
        return nullptr;
    }

    IAudioClient* audioClient = nullptr;
    hr = audioInterface->QueryInterface(IID_PPV_ARGS(&audioClient));
    audioInterface->Release();
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("no_audio_client", hr));
        CoUninitialize();
        return nullptr;
    }

    // Requesting float32/48000/stereo directly (matching what the mac helper emits and what
    // gui_app.py already assumes) rather than querying GetMixFormat: AUDCLNT_STREAMFLAGS_
    // AUTOCONVERTPCM tells the audio engine to resample/matrix into this format for us, so
    // we don't need our own SRC/channel-mixing code the way the mac side had to de-planarize.
    WAVEFORMATEX wfx = {};
    wfx.wFormatTag = WAVE_FORMAT_IEEE_FLOAT;
    wfx.nChannels = 2;
    wfx.nSamplesPerSec = 48000;
    wfx.wBitsPerSample = 32;
    wfx.nBlockAlign = static_cast<WORD>(wfx.nChannels * wfx.wBitsPerSample / 8);
    wfx.nAvgBytesPerSec = wfx.nSamplesPerSec * wfx.nBlockAlign;
    wfx.cbSize = 0;

    hr = audioClient->Initialize(
        AUDCLNT_SHAREMODE_SHARED,
        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK |
            AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
        0, 0, &wfx, nullptr);
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("initialize_failed", hr));
        audioClient->Release();
        CoUninitialize();
        return nullptr;
    }

    HANDLE sampleEvent = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!sampleEvent) {
        if (errorOut) *errorOut = dupString(errorJson("event_create_failed"));
        audioClient->Release();
        CoUninitialize();
        return nullptr;
    }
    hr = audioClient->SetEventHandle(sampleEvent);
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("set_event_failed", hr));
        CloseHandle(sampleEvent);
        audioClient->Release();
        CoUninitialize();
        return nullptr;
    }

    IAudioCaptureClient* captureClient = nullptr;
    hr = audioClient->GetService(IID_PPV_ARGS(&captureClient));
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("no_capture_client", hr));
        CloseHandle(sampleEvent);
        audioClient->Release();
        CoUninitialize();
        return nullptr;
    }

    HANDLE stopEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!stopEvent) {
        if (errorOut) *errorOut = dupString(errorJson("event_create_failed"));
        captureClient->Release();
        CloseHandle(sampleEvent);
        audioClient->Release();
        CoUninitialize();
        return nullptr;
    }

    hr = audioClient->Start();
    if (FAILED(hr)) {
        if (errorOut) *errorOut = dupString(errorJson("start_failed", hr));
        captureClient->Release();
        CloseHandle(stopEvent);
        CloseHandle(sampleEvent);
        audioClient->Release();
        CoUninitialize();
        return nullptr;
    }

    auto* handle = new CaptureHandle();
    handle->audioClient = audioClient;
    handle->captureClient = captureClient;
    handle->sampleEvent = sampleEvent;
    handle->stopEvent = stopEvent;
    handle->wfx = wfx;

    // See captureLoop's comment: wait for the worker thread to join the MTA before this
    // thread leaves it, so the process is never briefly without an MTA member.
    HANDLE mtaJoinedEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    handle->worker = std::thread(captureLoop, handle, mtaJoinedEvent);
    if (mtaJoinedEvent) {
        WaitForSingleObject(mtaJoinedEvent, INFINITE);
        CloseHandle(mtaJoinedEvent);
    }

    CoUninitialize();
    return handle;
}

__declspec(dllexport) int UndertowReadCapture(void* h, unsigned char* buf, int bufSize) {
    if (!h || !buf || bufSize <= 0) return 0;
    auto* handle = static_cast<CaptureHandle*>(h);

    std::unique_lock<std::mutex> lock(handle->bufMutex);
    handle->bufCv.wait(lock, [&] { return !handle->ring.empty() || handle->stopped.load(); });
    if (handle->ring.empty()) return 0;  // stopped with nothing left buffered

    int n = 0;
    while (n < bufSize && !handle->ring.empty()) {
        buf[n++] = handle->ring.front();
        handle->ring.pop_front();
    }
    lock.unlock();
    handle->bufCv.notify_all();  // wake a producer blocked waiting for room
    return n;
}

__declspec(dllexport) void UndertowStopCapture(void* h) {
    if (!h) return;
    auto* handle = static_cast<CaptureHandle*>(h);

    handle->stopped.store(true);
    SetEvent(handle->stopEvent);
    handle->bufCv.notify_all();

    if (handle->worker.joinable()) handle->worker.join();

    CloseHandle(handle->stopEvent);
    CloseHandle(handle->sampleEvent);
    delete handle;
}

}  // extern "C"
