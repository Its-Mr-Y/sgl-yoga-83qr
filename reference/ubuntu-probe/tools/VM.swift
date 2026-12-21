import Foundation
import Virtualization
let args = CommandLine.arguments
func url(_ s:String)->URL { URL(fileURLWithPath:s) }
let config = VZVirtualMachineConfiguration()
config.cpuCount = 3
config.memorySize = 4096 * 1024 * 1024
if args[1] == "efi" {
    let boot = VZEFIBootLoader()
    boot.variableStore = try VZEFIVariableStore(creatingVariableStoreAt: url("efivars"),options: [.allowOverwrite])
    config.bootLoader = boot
} else {
    let boot = VZLinuxBootLoader(kernelURL:url("Image"))
    boot.initialRamdiskURL = url(args[1]); boot.commandLine = "console=hvc0 " + args[2]
    config.bootLoader = boot
}
let disk = try VZDiskImageStorageDeviceAttachment(url:url(args[3]), readOnly:args[3] != "scratch.raw")
config.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment:disk)]
config.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
let port = VZVirtioConsoleDeviceSerialPortConfiguration()
port.attachment = VZFileHandleSerialPortAttachment(fileHandleForReading:nil,fileHandleForWriting:FileHandle.standardOutput)
config.serialPorts = [port]
let gpu = VZVirtioGraphicsDeviceConfiguration()
gpu.scanouts=[VZVirtioGraphicsScanoutConfiguration(widthInPixels:1440,heightInPixels:900)]
config.graphicsDevices = [gpu]
config.keyboards = [VZUSBKeyboardConfiguration()]
config.pointingDevices = [VZUSBScreenCoordinatePointingDeviceConfiguration()]
try config.validate()
let vm=VZVirtualMachine(configuration:config)
class Delegate: NSObject,VZVirtualMachineDelegate {
 func guestDidStop(_ virtualMachine:VZVirtualMachine){ exit(0) }
 func virtualMachine(_ virtualMachine:VZVirtualMachine,didStopWithError error:Error){print(error);exit(1)}
}
let delegate=Delegate();vm.delegate=delegate
vm.start{result in if case .failure(let error)=result { print(error);exit(1) }}
DispatchQueue.main.asyncAfter(deadline:.now()+180){ exit(2) }
RunLoop.main.run()
