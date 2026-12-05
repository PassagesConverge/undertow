// Undertow per-app audio capture helper.
//
// Usage:
//   AudioCapture list                 -> prints {"apps":[{"bundleId","name","pid"}, ...]} to stdout
//   AudioCapture capture <bundleId>   -> streams raw f32le/48000/stereo PCM for that app to stdout
//                                        until killed (SIGTERM/SIGINT).
//
// Requires macOS 13+ and the Screen Recording permission (TCC) — ScreenCaptureKit gates
// per-app audio capture under the same permission as screen capture.

import Foundation
import ScreenCaptureKit
import CoreMedia
import AppKit

func writeError(_ code: String) {
    let payload: [String: Any] = ["error": code]
    if let data = try? JSONSerialization.data(withJSONObject: payload) {
        FileHandle.standardError.write(data)
        FileHandle.standardError.write("\n".data(using: .utf8)!)
    }
}

// Common macOS apps that are Dock/Cmd-Tab visible (and so pass the .regular
// activation-policy filter below) but are never realistic audio sources. There's no
// ScreenCaptureKit/AppKit signal for "is this app currently making sound", so this is
// a hand-maintained denylist rather than something derived from API metadata.
let nonAudioBundleIdDenylist: Set<String> = [
    "com.apple.finder",
    "com.apple.systempreferences",
    "com.apple.ActivityMonitor",
    "com.apple.Terminal",
    "com.googlecode.iterm2",
    "com.apple.dt.Xcode",
    "com.apple.TextEdit",
    "com.apple.calculator",
    "com.apple.Console",
    "com.apple.keychainaccess",
    "com.apple.AppStore",
    "com.apple.SystemProfiler",
    "com.apple.FontBook",
    "com.apple.Automator",
    "com.apple.ScriptEditor2",
    "com.apple.DiskUtility",
    "com.apple.print.PrintCenter",
    "com.apple.ColorSyncUtility",
    "com.apple.DigitalColorMeter",
    "com.apple.archiveutility",
    "com.apple.dt.Instruments",
    "com.apple.Stickies",
    "com.apple.Preview",
]

func listApps() async {
    do {
        // Listing apps must never enter ScreenCaptureKit: startup, Refresh and
        // reopening after a permission change all run this command. NSWorkspace
        // supplies the picker without triggering screen-recording consent.
        // Resolve the selected app through ScreenCaptureKit only when capturing.
        let apps: [[String: Any]] = NSWorkspace.shared.runningApplications.compactMap { app in
            guard app.activationPolicy == .regular,
                  let bundleId = app.bundleIdentifier, !bundleId.isEmpty,
                  let name = app.localizedName, !name.isEmpty,
                  !nonAudioBundleIdDenylist.contains(bundleId)
            else { return nil }
            return ["bundleId": bundleId, "name": name, "pid": app.processIdentifier]
        }
        let payload: [String: Any] = ["apps": apps]
        let data = try JSONSerialization.data(withJSONObject: payload)
        FileHandle.standardOutput.write(data)
        FileHandle.standardOutput.write("\n".data(using: .utf8)!)
    } catch {
        writeError("app_listing_failed: \(error.localizedDescription)")
        exit(1)
    }
}

final class AudioOutput: NSObject, SCStreamOutput {
    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sampleBuffer.isValid else { return }
        guard let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(formatDesc)?.pointee
        else { return }
        guard let blockBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }

        let length = CMBlockBufferGetDataLength(blockBuffer)
        guard length > 0 else { return }

        // CMBlockBufferGetDataPointer only guarantees a pointer to the first contiguous
        // segment of the block buffer, not the whole thing. ScreenCaptureKit's audio
        // buffers aren't always backed by a single memory block (e.g. when the underlying
        // ring buffer wraps mid-callback), so reading the full `length` from that pointer
        // could walk past the first segment into unrelated heap memory -- heard as an
        // intermittent buzz spliced into the stream. CMBlockBufferCopyDataBytes flattens
        // the buffer correctly regardless of how many segments it's actually made of.
        var raw = [UInt8](repeating: 0, count: length)
        let copyStatus = raw.withUnsafeMutableBytes { dest in
            CMBlockBufferCopyDataBytes(blockBuffer, atOffset: 0, dataLength: length, destination: dest.baseAddress!)
        }
        guard copyStatus == kCMBlockBufferNoErr else { return }

        let channelCount = Int(asbd.mChannelsPerFrame)
        let nonInterleaved = (asbd.mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0

        guard nonInterleaved, channelCount > 1 else {
            // Already interleaved (or mono, where interleaving is a no-op): pass through.
            FileHandle.standardOutput.write(Data(raw))
            return
        }

        // ScreenCaptureKit delivers planar audio here (confirmed via ASBD: the
        // format's non-interleaved flag is set, and mBytesPerFrame describes a
        // single channel, not all channels combined). The flattened buffer holds
        // each channel's samples back-to-back (all of channel 0, then all of
        // channel 1, ...) rather than interleaved LRLR... ffmpeg's raw f32le
        // demuxer only understands interleaved samples, so this has to be
        // de-planarized here before writing to stdout.
        raw.withUnsafeBytes { rawBuf in
            let floatPointer = rawBuf.bindMemory(to: Float32.self)
            let floatsTotal = floatPointer.count
            let framesPerChannel = floatsTotal / channelCount

            var interleaved = [Float32](repeating: 0, count: framesPerChannel * channelCount)
            for channel in 0..<channelCount {
                let channelStart = channel * framesPerChannel
                for frame in 0..<framesPerChannel {
                    interleaved[frame * channelCount + channel] = floatPointer[channelStart + frame]
                }
            }

            interleaved.withUnsafeBufferPointer { buf in
                FileHandle.standardOutput.write(Data(buffer: buf))
            }
        }
    }
}

final class StreamStopper: NSObject, SCStreamDelegate {
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        writeError("stream_stopped: \(error.localizedDescription)")
        exit(1)
    }
}

func capture(bundleId: String) async {
    do {
        let content = try await SCShareableContent.current
        guard let app = content.applications.first(where: { $0.bundleIdentifier == bundleId }) else {
            writeError("app_not_found")
            exit(1)
        }
        guard let display = content.displays.first else {
            writeError("no_display")
            exit(1)
        }

        let filter = SCContentFilter(display: display, including: [app], exceptingWindows: [])

        let config = SCStreamConfiguration()
        config.capturesAudio = true
        config.excludesCurrentProcessAudio = true
        config.sampleRate = 48000
        config.channelCount = 2
        // Minimize the video side-capture SCStream still does internally even though we
        // only consume the .audio output.
        config.width = 2
        config.height = 2
        config.minimumFrameInterval = CMTime(value: 1, timescale: 1)
        config.showsCursor = false

        let output = AudioOutput()
        let delegate = StreamStopper()
        let stream = SCStream(filter: filter, configuration: config, delegate: delegate)
        try stream.addStreamOutput(output, type: .audio, sampleHandlerQueue: DispatchQueue(label: "undertow.audio.output"))
        try await stream.startCapture()

        // Run until killed (Python terminates this process on Stop/Leave/quit).
        while true {
            try await Task.sleep(nanoseconds: 1_000_000_000)
        }
    } catch {
        let captureError = error as NSError
        if captureError.domain == SCStreamErrorDomain
            && captureError.code == SCStreamError.Code.userDeclined.rawValue {
            writeError("screen_recording_permission_required")
        } else {
            writeError("capture_failed: \(error.localizedDescription)")
        }
        exit(1)
    }
}

@main
struct AudioCapture {
    static func main() async {
        let args = CommandLine.arguments
        guard args.count >= 2 else {
            FileHandle.standardError.write("Usage: AudioCapture list | capture <bundleId>\n".data(using: .utf8)!)
            exit(1)
        }

        switch args[1] {
        case "list":
            await listApps()
        case "capture":
            guard args.count >= 3 else {
                writeError("missing_bundle_id")
                exit(1)
            }
            await capture(bundleId: args[2])
        default:
            writeError("unknown_command")
            exit(1)
        }
    }
}
