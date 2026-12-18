// blackout-ai: gives the app Apple's on-device speech recognition and language model.
// Reads one JSON request per line, answers one JSON object per line. Nothing leaves this Mac.
import AVFoundation
import CoreMedia
import Foundation
import FoundationModels
import Speech

struct Problem: Error, CustomStringConvertible { let description: String }

func send(_ object: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: object) {
        FileHandle.standardOutput.write(data)
        FileHandle.standardOutput.write(Data([10]))
    }
}

func transcriber(_ language: String) async throws -> SpeechTranscriber {
    guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: language)) else {
        throw Problem(description: "This Mac cannot transcribe \(language)")
    }
    return SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [],
                             attributeOptions: [.audioTimeRange])
}

func installed(_ language: String) async -> Bool {
    guard let wanted = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: language)) else { return false }
    return await SpeechTranscriber.installedLocales.contains { $0.identifier(.bcp47) == wanted.identifier(.bcp47) }
}

func download(_ language: String) async throws {
    let module = try await transcriber(language)
    if let request = try await AssetInventory.assetInstallationRequest(supporting: [module]) {
        try await request.downloadAndInstall()
    }
}

func transcribe(_ path: String, _ language: String) async throws -> [[String: Any]] {
    let module = try await transcriber(language)
    let file = try AVAudioFile(forReading: URL(fileURLWithPath: path))
    let analyzer = SpeechAnalyzer(modules: [module])
    let reader = Task { () -> [(Double, String)] in
        var lines: [(Double, String)] = []
        for try await result in module.results {
            lines.append((result.range.start.seconds, String(result.text.characters)))
        }
        return lines
    }
    if let end = try await analyzer.analyzeSequence(from: file) {
        try await analyzer.finalizeAndFinish(through: end)
    } else {
        await analyzer.cancelAndFinishNow()
    }
    return try await reader.value.map { ["t": $0.0.isFinite ? $0.0 : 0.0, "text": $0.1] }
}

func ask(_ instructions: String, _ prompt: String) async throws -> String {
    // The permissive setting is the one Apple provides for summarising news. It only applies to plain text answers.
    let model = SystemLanguageModel(guardrails: .permissiveContentTransformations)
    let session = LanguageModelSession(model: model, instructions: instructions)
    let options = GenerationOptions(sampling: .greedy, maximumResponseTokens: 400)
    return try await session.respond(to: prompt, options: options).content
}

func modelState() -> String {
    switch SystemLanguageModel.default.availability {
    case .available: return "available"
    case .unavailable(let reason): return String(describing: reason)
    }
}

func handle(_ request: [String: Any]) async throws -> [String: Any] {
    let text = { (key: String) in request[key] as? String ?? "" }
    switch text("op") {
    case "status":
        return ["model": modelState(), "fr": await installed("fr-CA"), "en": await installed("en-CA")]
    case "download":
        try await download(text("language"))
        return [:]
    case "transcribe":
        return ["lines": try await transcribe(text("path"), text("language"))]
    case "ask":
        return ["answer": try await ask(text("instructions"), text("prompt"))]
    default:
        throw Problem(description: "Unknown request")
    }
}

while let line = readLine() {
    guard let data = line.data(using: .utf8),
          let request = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { continue }
    let id = request["id"] as? Int ?? 0
    do {
        var answer = try await handle(request)
        answer["id"] = id
        send(answer)
    } catch {
        send(["id": id, "error": String(describing: error)])
    }
}
