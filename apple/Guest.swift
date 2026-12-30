// Optional package smoke only. No host directories or network interfaces.
import Foundation
import Virtualization

func file(_ name: String) -> URL {
    URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent(name)
}

final class Guest: NSObject, VZVirtualMachineDelegate {
    func guestDidStop(_ machine: VZVirtualMachine) { exit(0) }
    func virtualMachine(_ machine: VZVirtualMachine, didStopWithError error: Error) {
        print(error)
        exit(1)
    }
}

guard VZLinuxRosettaDirectoryShare.availability == .installed else {
    print("This optional smoke test needs an existing Rosetta installation.")
    exit(2)
}
if CommandLine.arguments.dropFirst().first == "--check" { exit(0) }

let config = VZVirtualMachineConfiguration()
let loader = VZLinuxBootLoader(kernelURL: file("Image"))
loader.initialRamdiskURL = file("initrd")
loader.commandLine = "console=hvc0 quiet panic=1"
config.bootLoader = loader
config.cpuCount = min(5, VZVirtualMachineConfiguration.maximumAllowedCPUCount)
config.memorySize = 8 * 1024 * 1024 * 1024
config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
let port = VZVirtioConsoleDeviceSerialPortConfiguration()
port.attachment = VZFileHandleSerialPortAttachment(fileHandleForReading: nil,
                                                   fileHandleForWriting: FileHandle.standardOutput)
config.serialPorts = [port]
let translator = VZVirtioFileSystemDeviceConfiguration(tag: "rosetta")
translator.share = try VZLinuxRosettaDirectoryShare()
config.directorySharingDevices = [translator]
let input = try VZDiskImageStorageDeviceAttachment(url: file("input.tar"), readOnly: true)
config.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: input)]
try config.validate()
let machine = VZVirtualMachine(configuration: config)
let guest = Guest()
machine.delegate = guest
machine.start { result in
    if case .failure(let error) = result { print(error); exit(1) }
}
DispatchQueue.main.asyncAfter(deadline: .now() + 480) { print("Smoke test timed out"); exit(3) }
dispatchMain()
