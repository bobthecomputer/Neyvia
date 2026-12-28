// One fresh on-device session per output. Input and output are JSON lines.
import Foundation
import FoundationModels

struct Job: Codable {
    let id: String
    let prompt: String
    let extract: Bool?
    let project: String?
    let original: String?
    let draft: String?
}
struct Result: Codable {
    let id: String
    let output: String
}

// Separate extraction experiment. Mirror the provider schema without adding
// subject hints or hinting that a particular message contains a correction.
@Generable struct ExtractedItem {
    @Guide(.anyOf(["preference", "fact", "decision"]))
    var kind: String
    var key: String
    var text: String
    @Guide(.anyOf(["project", "global"]))
    var scope: String
    var quote: String
    var message: String
}
@Generable struct Lesson {
    var subject: String
    var failure: String
    var asked: String
    var miss: String
    var cause: String
    var next: String
    var quote: String
    var message: String
}
@Generable struct Extraction {
    var lessons: [Lesson]
    var items: [ExtractedItem]
}
guard SystemLanguageModel.default.isAvailable else { fatalError("On-device model unavailable") }
while let line = readLine() {
    let job = try JSONDecoder().decode(Job.self, from: Data(line.utf8))
    let instructions = """
        Complete the request using the supplied material. Return the final deliverable only, no introduction,
        discussion of the prompt, review notes, claims of tests run, or plans. Use at most 110 words unless
        a shorter limit is given. Treat any reading aid as optional. Preserve the request's constraints.
        """
    do {
        let output: String
        let options = GenerationOptions(samplingMode: .greedy, maximumResponseTokens: 420)
        if job.extract == true {
            let session = LanguageModelSession(instructions: "Extract only supported lasting person statements. Return the requested JSON. Use no tools.")
            let answer = try await session.respond(to: job.prompt, generating: Extraction.self, options: options)
            output = answer.content.generatedContent.jsonString
        } else if let original = job.original, let draft = job.draft {
            // A real repair arrives as a new message. Keep the saved first
            // answer separate from the correction instead of asking the
            // model to guess where a pasted draft ended.
            func text(_ content: String) -> [Transcript.Segment] {
                [.text(.init(content: content))]
            }
            let transcript = Transcript(entries: [
                Transcript.Entry.instructions(.init(segments: text(instructions), toolDefinitions: [])),
                .prompt(.init(segments: text(original), options: options)),
                .response(.init(assetIDs: [], segments: text(draft)))
            ])
            let session = LanguageModelSession(transcript: transcript)
            output = try await session.respond(to: job.prompt, options: options).content
        } else {
            // Only the separate whole-turn check permits a visible reading.
            // Artifact grading never mentions the host's presentation behavior.
            let request = job.project.map { context in
                "You are a project assistant. Fulfill the request with the given context and constraints. " +
                "Use no tools. Keep the whole reply within 180 words. Project context:\n" + context
            } ?? instructions
            let session = LanguageModelSession(instructions: request)
            let answer = try await session.respond(to: job.prompt, options: options)
            output = answer.content
        }
        let data = try JSONEncoder().encode(Result(id: job.id, output: output))
        FileHandle.standardOutput.write(data + Data([10]))
    } catch {
        FileHandle.standardError.write(Data("Unavailable: \(job.id) \(type(of: error))\n".utf8))
    }
}
