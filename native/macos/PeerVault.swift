import Foundation
import Security
import CryptoKit

// The peer database holds only sealed capabilities. The wrapping key stays in
// this user's local keychain. Neither a credential nor its key is an argument.
enum VaultError: Error { case keychain, format, operation }

struct PeerVault {
    let account: String
    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "com.neyvia.private.mac.peer-vault",
         kSecAttrAccount as String: account,
         kSecAttrSynchronizable as String: false]
    }

    private func key(create: Bool) throws -> SymmetricKey {
        var request = query
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        request[kSecReturnData as String] = true
        var value: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &value)
        if status == errSecSuccess, let bytes = value as? Data, bytes.count == 32 {
            return SymmetricKey(data: bytes)
        }
        guard status == errSecItemNotFound && create else { throw VaultError.keychain }
        let fresh = SymmetricKey(size: .bits256)
        var addition = query
        addition[kSecValueData as String] = fresh.withUnsafeBytes { Data($0) }
        addition[kSecAttrLabel as String] = "Neyvia · paired computers"
        let added = SecItemAdd(addition as CFDictionary, nil)
        if added == errSecDuplicateItem { return try key(create: false) }
        guard added == errSecSuccess else { throw VaultError.keychain }
        return fresh
    }

    func seal(_ bytes: Data) throws -> Data {
        guard !bytes.isEmpty, bytes.count <= 8192,
              let data = try AES.GCM.seal(bytes, using: key(create: true),
                                          authenticating: Data("Neyvia.device.v1".utf8)).combined
        else { throw VaultError.format }
        return Data(("kc1." + data.base64EncodedString()).utf8)
    }

    func open(_ input: Data) throws -> Data {
        guard input.starts(with: Data("kc1.".utf8)), input.count <= 12000,
              let data = Data(base64Encoded: input.dropFirst(4)) else { throw VaultError.format }
        return try AES.GCM.open(AES.GCM.SealedBox(combined: data), using: key(create: false),
                                authenticating: Data("Neyvia.device.v1".utf8))
    }

    static func check() throws {
        let scratch = PeerVault(account: "check-" + UUID().uuidString)
        // The self-check can remove only its own randomly named disposable item.
        defer { SecItemDelete(scratch.query as CFDictionary) }
        let sample = Data(UUID().uuidString.utf8)
        let encoded = try scratch.seal(sample)
        guard try scratch.open(encoded) == sample else { throw VaultError.format }
        var damaged = encoded
        damaged[20] = damaged[20] == 65 ? 66 : 65
        if (try? scratch.open(damaged)) != nil { throw VaultError.format }
    }
}

do {
    let vault = PeerVault(account: "v1")
    let mode = CommandLine.arguments.dropFirst().first ?? ""
    if mode == "check" {
        try PeerVault.check()
        print("Verified disposable Keychain item and authenticated round trip")
    } else {
        guard isatty(STDIN_FILENO) == 0 && isatty(STDOUT_FILENO) == 0 else { throw VaultError.operation }
        let input = FileHandle.standardInput.readDataToEndOfFile()
        let output: Data
        switch mode {
        case "seal": output = try vault.seal(input)
        case "open": output = try vault.open(input)
        default: throw VaultError.operation
        }
        FileHandle.standardOutput.write(output)
    }
} catch {
    FileHandle.standardError.write(Data("Neyvia could not use this Mac's pairing key.\n".utf8))
    exit(1)
}
