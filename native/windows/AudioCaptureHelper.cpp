// Undertow per-app audio capture helper (Windows).
//
// Usage:
//   AudioCaptureHelper list           -> prints {"apps":[{"id","name"}, ...]} to stdout
//   AudioCaptureHelper capture <pid>  -> streams raw f32le/48000/stereo PCM for that process
//                                        (and its child processes) to stdout until killed
//                                        (the GUI terminates this process on Stop/Leave/quit).
//
// Requires Windows 10 build 19041 (2004) or later -- that's when WASAPI process-loopback
// capture (ActivateAudioInterfaceAsync + VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK) shipped.
// Unlike the mac helper, there's no OS permission prompt gating this: no TCC/Screen
// Recording equivalent exists for process-loopback audio on Windows.
//
// This is the Windows analog of native/mac/AudioCapture.swift (ScreenCaptureKit there,
// WASAPI process loopback here), kept deliberately dependency-free (no WIL, no Media
// Foundation) since it only needs to run a simple blocking capture loop, not a full async
// app -- see native/windows/build.ps1 for how it's compiled.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <objbase.h>  // IMarshal, CoCreateFreeThreadedMarshaler
#include <mmreg.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>

#include <io.h>
#include <fcntl.h>
#include <cstdio>
#include <cstdlib>
#include <cwctype>
#include <string>
#include <vector>
#include <set>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "mmdevapi.lib")
#pragma comment(lib, "uuid.lib")
#pragma comment(lib, "user32.lib")

namespace {

void writeError(const std::string& code, HRESULT hr = S_OK) {
    std::string json = "{\"error\":\"" + code;
    if (hr != S_OK) {
        char buf[24];
        snprintf(buf, sizeof(buf), " (hr=0x%08lX)", static_cast<unsigned long>(hr));
        json += buf;
    }
    json += "\"}";
    fputs(json.c_str(), stderr);
    fputc('\n', stderr);
    fflush(stderr);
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
        size_t slash = path.find_last_of(L"\\/");
        std::wstring base = (slash == std::wstring::npos) ? path : path.substr(slash + 1);
        size_t dot = base.find_last_of(L'.');
        name = (dot == std::wstring::npos) ? base : base.substr(0, dot);
    }
    CloseHandle(process);

    if (name.empty()) return TRUE;
    if (nonAudioProcessDenylist().count(toLowerCopy(name))) return TRUE;

    results->push_back({pid, name});
    return TRUE;
}

void listApps() {
    std::vector<AppEntry> apps;
    EnumWindows(enumWindowsProc, reinterpret_cast<LPARAM>(&apps));

    std::string json = "{\"apps\":[";
    for (size_t i = 0; i < apps.size(); ++i) {
        if (i) json += ",";
        json += "{\"id\":\"" + std::to_string(apps[i].pid) + "\",\"name\":\"" +
                 jsonEscape(wideToUtf8(apps[i].name)) + "\"}";
    }
    json += "]}";
    fputs(json.c_str(), stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

// Minimal IActivateAudioInterfaceCompletionHandler implementation (no WIL): just enough
// to unblock a WaitForSingleObject once ActivateAudioInterfaceAsync's callback fires.
//
// Also implements IMarshal by aggregating CoCreateFreeThreadedMarshaler's marshaler:
// ActivateAudioInterfaceAsync's completion callback can fire on a different COM
// apartment/thread than the one that created this handler, and without free-threaded
// marshaling support the call fails immediately with E_ILLEGAL_METHOD_CALL (0x8000000E)
// -- this is exactly what WIL's FtmBase gives the Microsoft sample for free; since this
// helper deliberately skips WIL, it has to be wired up by hand here instead.
class ActivationHandler : public IActivateAudioInterfaceCompletionHandler {
public:
    ActivationHandler() : refCount_(1), marshaler_(nullptr) {
        completionEvent = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    }

    ~ActivationHandler() {
        if (marshaler_) marshaler_->Release();
        if (completionEvent) CloseHandle(completionEvent);
    }

    HRESULT Initialize() {
        return CoCreateFreeThreadedMarshaler(
            static_cast<IActivateAudioInterfaceCompletionHandler*>(this), &marshaler_);
    }

    HANDLE completionEvent;

    // IUnknown
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (riid == __uuidof(IUnknown) || riid == __uuidof(IActivateAudioInterfaceCompletionHandler)) {
            *ppv = static_cast<IActivateAudioInterfaceCompletionHandler*>(this);
            AddRef();
            return S_OK;
        }
        if (riid == __uuidof(IMarshal) && marshaler_) {
            return marshaler_->QueryInterface(riid, ppv);
        }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    ULONG STDMETHODCALLTYPE AddRef() override {
        return static_cast<ULONG>(InterlockedIncrement(&refCount_));
    }
    ULONG STDMETHODCALLTYPE Release() override {
        LONG r = InterlockedDecrement(&refCount_);
        if (r == 0) delete this;
        return static_cast<ULONG>(r);
    }

    // IActivateAudioInterfaceCompletionHandler
    HRESULT STDMETHODCALLTYPE ActivateCompleted(IActivateAudioInterfaceAsyncOperation*) override {
        SetEvent(completionEvent);
        return S_OK;
    }

private:
    LONG refCount_;
    IUnknown* marshaler_;
};

int captureCommand(DWORD pid) {
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr)) {
        writeError("com_init_failed", hr);
        return 1;
    }

    ActivationHandler* handler = new ActivationHandler();
    if (!handler->completionEvent) {
        writeError("event_create_failed");
        handler->Release();
        return 1;
    }
    hr = handler->Initialize();
    if (FAILED(hr)) {
        writeError("marshaler_init_failed", hr);
        handler->Release();
        return 1;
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
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, __uuidof(IAudioClient), &activateParams, handler, &asyncOp);
    if (FAILED(hr)) {
        writeError("activate_failed", hr);
        handler->Release();
        return 1;
    }

    WaitForSingleObject(handler->completionEvent, INFINITE);

    HRESULT activateResult = E_FAIL;
    IUnknown* audioInterface = nullptr;
    hr = asyncOp->GetActivateResult(&activateResult, &audioInterface);
    if (asyncOp) asyncOp->Release();
    handler->Release();

    if (FAILED(hr) || FAILED(activateResult) || !audioInterface) {
        writeError("app_not_found", FAILED(hr) ? hr : activateResult);
        if (audioInterface) audioInterface->Release();
        return 1;
    }

    IAudioClient* audioClient = nullptr;
    hr = audioInterface->QueryInterface(IID_PPV_ARGS(&audioClient));
    audioInterface->Release();
    if (FAILED(hr)) {
        writeError("no_audio_client", hr);
        return 1;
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
        writeError("initialize_failed", hr);
        audioClient->Release();
        return 1;
    }

    HANDLE sampleEvent = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!sampleEvent) {
        writeError("event_create_failed");
        audioClient->Release();
        return 1;
    }
    hr = audioClient->SetEventHandle(sampleEvent);
    if (FAILED(hr)) {
        writeError("set_event_failed", hr);
        CloseHandle(sampleEvent);
        audioClient->Release();
        return 1;
    }

    IAudioCaptureClient* captureClient = nullptr;
    hr = audioClient->GetService(IID_PPV_ARGS(&captureClient));
    if (FAILED(hr)) {
        writeError("no_capture_client", hr);
        CloseHandle(sampleEvent);
        audioClient->Release();
        return 1;
    }

    // Raw PCM to stdout: must switch the CRT stream to binary mode first, or the default
    // text-mode LF -> CRLF translation will corrupt any 0x0A byte inside the float samples.
    _setmode(_fileno(stdout), _O_BINARY);

    hr = audioClient->Start();
    if (FAILED(hr)) {
        writeError("start_failed", hr);
        captureClient->Release();
        CloseHandle(sampleEvent);
        audioClient->Release();
        return 1;
    }

    std::vector<BYTE> silence;

    for (;;) {
        DWORD waitResult = WaitForSingleObject(sampleEvent, 2000);
        if (waitResult != WAIT_OBJECT_0) continue;

        UINT32 framesAvailable = 0;
        while (SUCCEEDED(captureClient->GetNextPacketSize(&framesAvailable)) && framesAvailable > 0) {
            BYTE* data = nullptr;
            DWORD flags = 0;
            hr = captureClient->GetBuffer(&data, &framesAvailable, &flags, nullptr, nullptr);
            if (FAILED(hr)) break;

            DWORD bytesToWrite = framesAvailable * wfx.nBlockAlign;
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                // The data pointer isn't guaranteed valid when this flag is set -- write
                // explicit zeros instead so downstream timing stays continuous.
                if (silence.size() < bytesToWrite) silence.resize(bytesToWrite, 0);
                fwrite(silence.data(), 1, bytesToWrite, stdout);
            } else {
                fwrite(data, 1, bytesToWrite, stdout);
            }
            fflush(stdout);

            captureClient->ReleaseBuffer(framesAvailable);
        }
    }
}

}  // namespace

int wmain(int argc, wchar_t* argv[]) {
    if (argc < 2) {
        fwprintf(stderr, L"Usage: AudioCaptureHelper list | capture <pid>\n");
        return 1;
    }

    std::wstring command = argv[1];
    if (command == L"list") {
        listApps();
        return 0;
    }
    if (command == L"capture") {
        if (argc < 3) {
            writeError("missing_pid");
            return 1;
        }
        DWORD pid = wcstoul(argv[2], nullptr, 10);
        if (pid == 0) {
            writeError("invalid_pid");
            return 1;
        }
        return captureCommand(pid);
    }

    writeError("unknown_command");
    return 1;
}
