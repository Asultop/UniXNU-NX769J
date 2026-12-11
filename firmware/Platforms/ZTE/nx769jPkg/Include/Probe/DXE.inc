// Stage-1 firmware modules. Variables use the emulated RAM store.
  INF MdeModulePkg/Core/Dxe/DxeMain.inf
  INF MdeModulePkg/Universal/PCD/Dxe/Pcd.inf
  INF Binaries/nx769j/QcomPkg/Drivers/EnvDxe/EnvDxe.inf
!if $(NX769J_CDC_HAL) == 1
  INF Binaries/nx769j/QcomPkg/Drivers/HALIOMMUDxe/HALIOMMUDxe.inf
!endif
  INF MdeModulePkg/Universal/ReportStatusCodeRouter/RuntimeDxe/ReportStatusCodeRouterRuntimeDxe.inf
  INF MdeModulePkg/Universal/StatusCodeHandler/RuntimeDxe/StatusCodeHandlerRuntimeDxe.inf
  INF MdeModulePkg/Core/RuntimeDxe/RuntimeDxe.inf
  INF ArmPkg/Drivers/CpuDxe/CpuDxe.inf
  INF ArmPkg/Drivers/ArmGicDxe/ArmGicDxe.inf
  INF EmbeddedPkg/MetronomeDxe/MetronomeDxe.inf
  INF ArmPkg/Drivers/TimerDxe/TimerDxe.inf
  INF MdeModulePkg/Universal/ResetSystemRuntimeDxe/ResetSystemRuntimeDxe.inf
  INF MdeModulePkg/Universal/Variable/RuntimeDxe/VariableRuntimeDxe.inf
  INF nx769jPkg/Drivers/NoCapsuleRuntimeDxe/NoCapsuleRuntimeDxe.inf
  INF MdeModulePkg/Universal/WatchdogTimerDxe/WatchdogTimer.inf
  INF MdeModulePkg/Universal/SecurityStubDxe/SecurityStubDxe.inf
  INF EmbeddedPkg/EmbeddedMonotonicCounter/EmbeddedMonotonicCounter.inf
  INF EmbeddedPkg/RealTimeClockRuntimeDxe/RealTimeClockRuntimeDxe.inf
  INF MdeModulePkg/Universal/PrintDxe/PrintDxe.inf
  INF MdeModulePkg/Universal/DevicePathDxe/DevicePathDxe.inf
  INF MdeModulePkg/Universal/HiiDatabaseDxe/HiiDatabaseDxe.inf
  INF SiliciumPkg/Drivers/SimpleFbDxe/SimpleFbDxe.inf
  INF MdeModulePkg/Universal/Console/ConPlatformDxe/ConPlatformDxe.inf
  INF MdeModulePkg/Universal/Console/ConSplitterDxe/ConSplitterDxe.inf
  INF MdeModulePkg/Universal/Console/GraphicsConsoleDxe/GraphicsConsoleDxe.inf
  # USB input: XHCI host controller, then the bus and the keyboard driver.
  INF MdeModulePkg/Bus/Pci/XhciDxe/XhciDxe.inf
  INF MdeModulePkg/Bus/Usb/UsbBusDxe/UsbBusDxe.inf
  INF MdeModulePkg/Bus/Usb/UsbKbDxe/UsbKbDxe.inf
  INF MdeModulePkg/Universal/BdsDxe/BdsDxe.inf
  INF nx769jPkg/Drivers/Nx769jKeysDxe/Nx769jKeysDxe.inf
  INF SiliciumPkg/Drivers/KeypadDxe/KeypadDxe.inf
  INF Binaries/nx769j/QcomPkg/Drivers/SPMIDxe/SPMIDxe.inf
  INF Binaries/nx769j/QcomPkg/Drivers/PmicDxe/PmicDxeLa.inf
  # The XNU loader. UniXNU's `xnu` entry type needs UNIXNU_LOADER_PROTOCOL,
  # which only this driver installs; without it the entry returns Unsupported.
  INF DarwinBootPkg/Driver/DarwinBoot.inf
  INF UniXNUPkg/Driver/UniXNUDxe/UniXNUDxe.inf
!if $(NX769J_POWER_ON_MENU) == 1
  FILE APPLICATION = 9B665204-A133-47A2-9396-9E2B370A4E25 {
    SECTION PE32 = Binaries/nx769j/Nx769jPowerOnMenu.efi
    SECTION UI = "UniXNU"
  }
!elseif $(NX769J_RECOVERY_MENU) == 1
  # Keep the application GUID used by UniXNUDxe's FV boot option.
  FILE APPLICATION = 9B665204-A133-47A2-9396-9E2B370A4E25 {
    SECTION PE32 = Binaries/nx769j/Nx769jRecoveryMenu.efi
    SECTION UI = "UniXNU"
  }
!else
  INF UniXNUPkg/Application/UniXNU/UniXNU.inf
!endif

  # Select the ramdisk layout used by this entry point.
!if $(NX769J_POWER_ON_MENU) == 1
  INF nx769jPkg/Drivers/Nx769jRecoveryFatDxe/Nx769jPowerOnFatDxe.inf
!elseif $(NX769J_RECOVERY_MENU) == 1
  INF nx769jPkg/Drivers/Nx769jRecoveryFatDxe/Nx769jRecoveryFatDxe.inf
!else
  INF UniXNUPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf
!endif
  INF MdeModulePkg/Universal/Disk/DiskIoDxe/DiskIoDxe.inf
  INF MdeModulePkg/Universal/Disk/UnicodeCollation/EnglishDxe/EnglishDxe.inf
  INF FatPkg/EnhancedFatDxe/Fat.inf
