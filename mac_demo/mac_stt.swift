// macOS built-in speech-to-text helper for the demo.
// Records from the default microphone and transcribes with SFSpeechRecognizer
// (on-device when the locale supports it).
//
// Built as MacSTT.app and launched with `open` so macOS attributes the
// Microphone / Speech Recognition permissions to this app, not to the terminal.
//
// Usage: MacSTT --out FILE [--partial FILE] [--stop-file FILE] [--locale cs-CZ]
//        MacSTT --out FILE --file AUDIO.wav [--locale cs-CZ]   (transcribe a file)
// Recording stops when the stop file appears, after SILENCE_SECONDS without new
// words, or after MAX_SECONDS. The final transcript is written to --out
// (an empty file means nothing was heard; a line starting "ERROR:" is a failure).
import AVFoundation
import Foundation
import Speech

let SILENCE_SECONDS = 1.8
let MAX_SECONDS = 30.0

var options: [String: String] = ["--locale": "cs-CZ"]
var argIndex = 1
let argv = CommandLine.arguments
while argIndex + 1 < argv.count {
    options[argv[argIndex]] = argv[argIndex + 1]
    argIndex += 2
}
guard let outPath = options["--out"] else {
    FileHandle.standardError.write("usage: MacSTT --out FILE [--partial FILE] [--stop-file FILE] [--locale ID]\n".data(using: .utf8)!)
    exit(64)
}
let partialPath = options["--partial"]
let stopPath = options["--stop-file"]
let localeId = options["--locale"]!
let debugPath = options["--debug"]
var debugLines: [String] = []
func debug(_ line: String) {
    guard let debugPath = debugPath else { return }
    debugLines.append(line)
    try? debugLines.joined(separator: "\n").write(toFile: debugPath, atomically: true, encoding: .utf8)
}

func write(_ text: String, to path: String) {
    try? text.write(toFile: path, atomically: true, encoding: .utf8)
}

var peakRef: () -> Float = { 0 }
func done(_ text: String, code: Int32 = 0) -> Never {
    debug("peak level: \(peakRef()) transcript: \(text)")
    write(text, to: outPath)
    exit(code)
}

func fail(_ message: String) -> Never { done("ERROR: \(message)", code: 2) }

let authSemaphore = DispatchSemaphore(value: 0)
var authStatus = SFSpeechRecognizerAuthorizationStatus.notDetermined
SFSpeechRecognizer.requestAuthorization { status in
    authStatus = status
    authSemaphore.signal()
}
authSemaphore.wait()
guard authStatus == .authorized else {
    fail("Speech Recognition not allowed (System Settings > Privacy & Security > Speech Recognition > MacSTT)")
}

debug("speech auth: \(authStatus.rawValue)")

guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeId)), recognizer.isAvailable else {
    fail("recognizer for \(localeId) unavailable")
}

// File mode (used by the M5 gateway): transcribe a recorded WAV, no microphone.
if let filePath = options["--file"] {
    let fileRequest = SFSpeechURLRecognitionRequest(url: URL(fileURLWithPath: filePath))
    fileRequest.shouldReportPartialResults = false
    if recognizer.supportsOnDeviceRecognition { fileRequest.requiresOnDeviceRecognition = true }
    let fileTask = recognizer.recognitionTask(with: fileRequest) { result, error in
        DispatchQueue.main.async {
            if let result = result, result.isFinal { done(result.bestTranscription.formattedString) }
            if let error = error {
                let nsError = error as NSError
                // 1110 = "No speech detected": report as empty transcript.
                if nsError.code == 1110 { done("") }
                fail("recognition error: \(error.localizedDescription)")
            }
        }
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + 60) { _ = fileTask; fail("file transcription timeout") }
    RunLoop.main.run()
}

let micSemaphore = DispatchSemaphore(value: 0)
var micGranted = false
AVCaptureDevice.requestAccess(for: .audio) { granted in
    micGranted = granted
    micSemaphore.signal()
}
micSemaphore.wait()
debug("mic granted: \(micGranted)")
guard micGranted else {
    fail("Microphone not allowed (System Settings > Privacy & Security > Microphone > MacSTT)")
}

let request = SFSpeechAudioBufferRecognitionRequest()
request.shouldReportPartialResults = true
if recognizer.supportsOnDeviceRecognition {
    request.requiresOnDeviceRecognition = true
}
debug("locale \(localeId) on-device: \(recognizer.supportsOnDeviceRecognition)")

let engine = AVAudioEngine()
let input = engine.inputNode
let format = input.outputFormat(forBus: 0)
guard format.sampleRate > 0 else { fail("no microphone input (check Microphone permission for MacSTT)") }
debug("input format: \(format)")
var peak: Float = 0
input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
    request.append(buffer)
    if debugPath != nil, let data = buffer.floatChannelData?[0] {
        for i in 0..<Int(buffer.frameLength) { peak = max(peak, abs(data[i])) }
    }
}

peakRef = { peak }
var transcript = ""
var lastChange = Date()
let started = Date()
var finished = false

func finish() {
    if finished { return }
    finished = true
    engine.stop()
    input.removeTap(onBus: 0)
    request.endAudio()
}

let task = recognizer.recognitionTask(with: request) { result, error in
    DispatchQueue.main.async {
        if let result = result {
            let text = result.bestTranscription.formattedString
            if text != transcript {
                transcript = text
                lastChange = Date()
                if let partialPath = partialPath { write(text, to: partialPath) }
            }
            if result.isFinal { done(transcript) }
        }
        if let error = error {
            debug("recognition error: \(error)")
            if finished || !transcript.isEmpty { done(transcript) }
            fail("recognition error: \(error.localizedDescription)")
        }
    }
}

engine.prepare()
do { try engine.start() } catch { fail("cannot start microphone: \(error.localizedDescription)") }
if let partialPath = partialPath { write("", to: partialPath) }

// Stop-file / silence / max-duration watchdog.
Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { _ in
    let now = Date()
    if let stopPath = stopPath, FileManager.default.fileExists(atPath: stopPath) { finish() }
    if now.timeIntervalSince(started) > MAX_SECONDS { finish() }
    if !transcript.isEmpty && now.timeIntervalSince(lastChange) > SILENCE_SECONDS { finish() }
}

// Safety net if the recognizer never delivers a final result.
DispatchQueue.main.asyncAfter(deadline: .now() + MAX_SECONDS + 5) {
    _ = task
    done(transcript)
}

RunLoop.main.run()
