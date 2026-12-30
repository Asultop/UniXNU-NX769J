// SPDX-License-Identifier: BSD-2-Clause-Patent
// Preferences-only fallbacks for NX769J iOS 27.0.1.
#include "Nx769jSettingsCompatCore.h"

#if defined(__APPLE__)
#include <Foundation/Foundation.h>
#include <TargetConditionals.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <mach/mach.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <unistd.h>

typedef struct {
  IMP UrlPathClass;
  IMP UrlPathInstance;
  IMP SaCapacity;
  IMP SaUsed;
  IMP StDeviceSize;
  IMP StStorageSpace;
  IMP AboutDeviceName;
  IMP SaVolumeOptions;
  IMP SaVolumeSimple;
  IMP SaSizerOptions;
  IMP SaSizerSimple;
  volatile int HooksInstalled;
} Nx769jSettingsHooks;

static Nx769jSettingsHooks gHooks;
static bool gTargetProcess;
static volatile int gInstallScheduled;

static void NxLog(const char *Message) {
  fprintf(stderr, "[nx769j-settings] %s\n", Message);
}

static bool NxIsMissingDeviceName(NSString *Text) {
  if (Text == nil || ![Text isKindOfClass:[NSString class]] || Text.length == 0) {
    return true;
  }
  return [Text isEqualToString:@"(null)"] ||
         [Text caseInsensitiveCompare:@"unknown"] == NSOrderedSame ||
         [Text isEqualToString:@"--"];
}

static bool NxQueryDiskStats(Nx769jDiskStats *Stats) {
  struct statfs Root;
  struct statfs Var;
  uint64_t RootTotal = 0;
  uint64_t RootFree = 0;
  uint64_t VarTotal = 0;
  uint64_t VarFree = 0;

  const bool HaveRoot = statfs("/", &Root) == 0 &&
      Nx769jVolumeBytes(Root.f_blocks, Root.f_bavail, Root.f_bsize, &RootTotal, &RootFree);
  if (statfs("/private/var", &Var) != 0 || !Var.f_fstypename[0] ||
      strcmp(Var.f_fstypename, "ramfs") == 0 ||
      !Nx769jVolumeBytes(Var.f_blocks, Var.f_bavail, Var.f_bsize, &VarTotal, &VarFree)) {
    return false;
  }
  if (HaveRoot && memcmp(&Root.f_fsid, &Var.f_fsid, sizeof(Var.f_fsid)) == 0)
    RootTotal = RootFree = 0;
  if (RootTotal > INT64_MAX - VarTotal) return false;
  if (!Nx769jComputeDiskStats(RootTotal, RootFree, VarTotal, VarFree, Stats))
    return false;
  static volatile int Logged;
  if (__atomic_exchange_n(&Logged, 1, __ATOMIC_RELAXED) == 0) {
    fprintf(stderr,
            "[nx769j-settings] Data mount=%s type=%s total=%llu free=%llu used=%llu\n",
            Var.f_mntfromname, Var.f_fstypename,
            (unsigned long long)Stats->total_bytes,
            (unsigned long long)Stats->free_bytes,
            (unsigned long long)Stats->used_bytes);
  }
  return true;
}

static bool NxMethodReturnMatches(Method Method, const char *Allowed) {
  const char *Types;
  if (Method == NULL || Allowed == NULL) {
    return false;
  }
  Types = method_getTypeEncoding(Method);
  return Types != NULL && strchr(Allowed, Types[0]) != NULL;
}

static bool NxInstallClassHook(Class Class, const char *Name, IMP Replacement,
                               IMP *Original, const char *Returns) {
  Method Method = class_getClassMethod(Class, sel_registerName(Name));
  if (Method == NULL || !NxMethodReturnMatches(Method, Returns)) {
    return false;
  }
  if (Original != NULL && *Original == NULL) {
    *Original = method_getImplementation(Method);
  }
  method_setImplementation(Method, Replacement);
  return true;
}

static bool NxInstallInstanceHook(Class Class, const char *Name, IMP Replacement,
                                  IMP *Original, const char *Returns) {
  Method Method = class_getInstanceMethod(Class, sel_registerName(Name));
  if (Method == NULL || !NxMethodReturnMatches(Method, Returns)) {
    return false;
  }
  if (Original != NULL && *Original == NULL) {
    *Original = method_getImplementation(Method);
  }
  method_setImplementation(Method, Replacement);
  return true;
}

static id NxUrlPathClass(id Self, SEL Command, NSString *Path, BOOL Directory) {
  typedef id (*Function)(id, SEL, NSString *, BOOL);
  if (Path == nil) {
    NxLog("NSURL class path was nil; returning nil");
    return nil;
  }
  return ((Function)gHooks.UrlPathClass)(Self, Command, Path, Directory);
}

static id NxUrlPathInstance(id Self, SEL Command, NSString *Path, BOOL Directory) {
  typedef id (*Function)(id, SEL, NSString *, BOOL);
  if (Path == nil) {
    NxLog("NSURL instance path was nil; returning nil");
    return nil;
  }
  return ((Function)gHooks.UrlPathInstance)(Self, Command, Path, Directory);
}

static uint64_t NxSaCapacity(id Self, SEL Command) {
  typedef uint64_t (*Function)(id, SEL);
  uint64_t Original = gHooks.SaCapacity != NULL
                          ? ((Function)gHooks.SaCapacity)(Self, Command)
                          : 0;
  Nx769jDiskStats Stats;
  if (Original == 0 && NxQueryDiskStats(&Stats)) {
    return Stats.total_bytes;
  }
  return Original;
}

static uint64_t NxSaUsed(id Self, SEL Command) {
  typedef uint64_t (*Function)(id, SEL);
  uint64_t Original = gHooks.SaUsed != NULL
                          ? ((Function)gHooks.SaUsed)(Self, Command)
                          : 0;
  Nx769jDiskStats Stats;
  if (Original == 0 && NxQueryDiskStats(&Stats)) {
    return Stats.used_bytes;
  }
  return Original;
}

static int64_t NxStDeviceSize(id Self, SEL Command) {
  typedef int64_t (*Function)(id, SEL);
  int64_t Original = gHooks.StDeviceSize != NULL
                         ? ((Function)gHooks.StDeviceSize)(Self, Command)
                         : 0;
  Nx769jDiskStats Stats;
  if (NxQueryDiskStats(&Stats) &&
      (Original <= 0 || (uint64_t)Original < Stats.free_bytes)) {
    return (int64_t)Stats.total_bytes;
  }
  return Original;
}

static id NxStStorageSpace(id Self, SEL Command) {
  typedef id (*Function)(id, SEL);
  id Original = gHooks.StStorageSpace != NULL
                    ? ((Function)gHooks.StStorageSpace)(Self, Command)
                    : nil;
  Nx769jDiskStats Stats;
  SEL TotalSelector = sel_registerName("totalBytes");
  SEL UsedSelector = sel_registerName("usedBytes");
  bool Invalid = Original == nil;

  if (!Invalid && [Original respondsToSelector:TotalSelector] &&
      [Original respondsToSelector:UsedSelector]) {
    int64_t Total = ((int64_t (*)(id, SEL))objc_msgSend)(Original, TotalSelector);
    int64_t Used = ((int64_t (*)(id, SEL))objc_msgSend)(Original, UsedSelector);
    Invalid = Total <= 0 || Used < 0 || Used > Total;
  }
  if (!Invalid || !NxQueryDiskStats(&Stats)) {
    return Original;
  }

  Class SpaceClass = objc_getClass("STStorageSpace");
  SEL AllocSelector = sel_registerName("alloc");
  SEL InitSelector = sel_registerName("initWithTotal:free:purgeable:");
  if (SpaceClass == Nil || ![SpaceClass respondsToSelector:AllocSelector] ||
      ![SpaceClass instancesRespondToSelector:InitSelector]) {
    return Original;
  }
  id Space = ((id (*)(id, SEL))objc_msgSend)((id)SpaceClass, AllocSelector);
  Space = ((id (*)(id, SEL, int64_t, int64_t, int64_t))objc_msgSend)(
      Space, InitSelector, (int64_t)Stats.total_bytes,
      (int64_t)Stats.free_bytes, (int64_t)0);
  return Space != nil ? [Space autorelease] : Original;
}

static bool NxResponds(id Object, SEL Command) {
  return Object != nil && [Object respondsToSelector:Command];
}

static void NxSetUnsignedValue(id Object, const char *Selector, uint64_t Value) {
  SEL Command = sel_registerName(Selector);
  if (NxResponds(Object, Command)) {
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(Object, Command, Value);
  }
}

static id NxBuildStorageResult(void) {
  Nx769jDiskStats Stats;
  Class ResultsClass = objc_getClass("SAAppSizerResults");
  if (ResultsClass == Nil || !NxQueryDiskStats(&Stats)) return nil;
  id Results = ((id (*)(id, SEL))objc_msgSend)((id)ResultsClass,
                                               sel_registerName("alloc"));
  Results = ((id (*)(id, SEL))objc_msgSend)(Results, sel_registerName("init"));
  if (Results == nil) return nil;

  NxSetUnsignedValue(Results, "setDiskCapacity:", Stats.total_bytes);
  NxSetUnsignedValue(Results, "setDiskUsed:", Stats.used_bytes);
  NxSetUnsignedValue(Results, "setRawDiskedUsed:", Stats.used_bytes);
  NxSetUnsignedValue(Results, "setRawDiskUsed:", Stats.used_bytes);
  NxSetUnsignedValue(Results, "setAPFSDiskUsed:", Stats.used_bytes);

  SEL SystemSelector = sel_registerName("systemApp");
  if (NxResponds(Results, SystemSelector)) {
    id System = ((id (*)(id, SEL))objc_msgSend)(Results, SystemSelector);
    if (System != nil) {
      NxSetUnsignedValue(System, "setFixedSize:", 0);
      NxSetUnsignedValue(System, "setDataSize:", 0);
      NxSetUnsignedValue(System, "setPhysicalSize:", 0);
    }
  }
  SEL DataSelector = sel_registerName("systemDataApp");
  if (NxResponds(Results, DataSelector)) {
    id SystemData = ((id (*)(id, SEL))objc_msgSend)(Results, DataSelector);
    if (SystemData != nil) {
      NxSetUnsignedValue(SystemData, "setFixedSize:", 0);
      NxSetUnsignedValue(SystemData, "setDataSize:", Stats.used_bytes);
      NxSetUnsignedValue(SystemData, "setPhysicalSize:", Stats.used_bytes);
    }
  }
  SEL Populate = sel_registerName("populateAppsData");
  if (NxResponds(Results, Populate)) {
    ((void (*)(id, SEL))objc_msgSend)(Results, Populate);
  }
  SEL Update = sel_registerName("updateTimestamp");
  if (NxResponds(Results, Update)) {
    ((void (*)(id, SEL))objc_msgSend)(Results, Update);
  }
  SEL Status = sel_registerName("setStatus:");
  if (NxResponds(Results, Status)) {
    ((void (*)(id, SEL, long))objc_msgSend)(Results, Status, 0L);
  }
  return Results;
}

static id NxBuildVolumeResult(id URL) {
  Nx769jDiskStats Stats;
  Class InfoClass = objc_getClass("SAVolumeSizeInfo");
  if (InfoClass == Nil || !NxQueryDiskStats(&Stats)) return nil;
  id Info = ((id (*)(id, SEL))objc_msgSend)((id)InfoClass,
                                            sel_registerName("alloc"));
  Info = ((id (*)(id, SEL))objc_msgSend)(Info, sel_registerName("init"));
  if (Info == nil) return nil;

  NxSetUnsignedValue(Info, "setCapacity:", Stats.total_bytes);
  NxSetUnsignedValue(Info, "setUsed:", Stats.used_bytes);
  NxSetUnsignedValue(Info, "setRawUsed:", Stats.used_bytes);
  NxSetUnsignedValue(Info, "setPurgeableSize:", 0);
  SEL Mounted = sel_registerName("setMountedOn:");
  if (NxResponds(Info, Mounted)) {
    id MountPath = @"/private/var";
    SEL PathSelector = sel_registerName("path");
    if (NxResponds(URL, PathSelector)) {
      id URLPath = ((id (*)(id, SEL))objc_msgSend)(URL, PathSelector);
      if ([URLPath isKindOfClass:[NSString class]] && [URLPath length] != 0) {
        MountPath = URLPath;
      }
    }
    ((void (*)(id, SEL, id))objc_msgSend)(Info, Mounted, MountPath);
  }
  return Info;
}

typedef BOOL (^NxStorageCompletion)(id, NSError *);

static void NxDispatchAppSizerCompletion(id Completion) {
  if (Completion == nil) return;
  NxStorageCompletion Handler = (NxStorageCompletion)[Completion copy];
  dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{
    @autoreleasepool {
      id Results = NxBuildStorageResult();
      if (Results != nil) {
        (void)Handler(Results, nil);
      } else {
        (void)Handler(nil, [NSError errorWithDomain:@"NX769JStorage"
                                               code:1
                                           userInfo:nil]);
      }
    }
  });
}

static void NxDispatchVolumeCompletion(id URL, id Completion) {
  if (Completion == nil) return;
  NxStorageCompletion Handler = (NxStorageCompletion)[Completion copy];
  dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{
    @autoreleasepool {
      id Info = NxBuildVolumeResult(URL);
      if (Info != nil) {
        (void)Handler(Info, nil);
      } else {
        (void)Handler(nil, [NSError errorWithDomain:@"NX769JStorage"
                                               code:2
                                           userInfo:nil]);
      }
    }
  });
}

static void NxSaVolumeOptions(id Self, SEL Command, id URL, uint64_t Options,
                             id Completion) {
  (void)Self;
  (void)Command;
  (void)Options;
  // Direct NX769J Data reports clones=0, so SAF cannot complete attribution.
  NxDispatchVolumeCompletion(URL, Completion);
}

static void NxSaVolumeSimple(id Self, SEL Command, id URL, id Completion) {
  (void)Self;
  (void)Command;
  NxDispatchVolumeCompletion(URL, Completion);
}

static void NxSaSizerOptions(id Self, SEL Command, uint64_t Options,
                            id Completion) {
  (void)Self;
  (void)Command;
  (void)Options;
  // Keep the live aggregate capacity available even when spaceattributiond
  // exits after checking unsupported clone mapping.
  NxDispatchAppSizerCompletion(Completion);
}

static void NxSaSizerSimple(id Self, SEL Command, id Completion) {
  (void)Self;
  (void)Command;
  NxDispatchAppSizerCompletion(Completion);
}

static NSString *NxAboutDeviceName(id Self, SEL Command, id Specifier) {
  typedef NSString *(*Function)(id, SEL, id);
  NSString *Original = gHooks.AboutDeviceName != NULL
                           ? ((Function)gHooks.AboutDeviceName)(Self, Command,
                                                               Specifier)
                           : nil;
  return NxIsMissingDeviceName(Original) ? @"iPhone" : Original;
}

static void NxInstallHooks(void) {
  Class UrlClass;
  Class SaClass;
  Class StClass;
  Class AboutClass;
  Class SaVolumeClass;
  Class SaSizerClass;

  if (!gTargetProcess ||
      __atomic_load_n(&gHooks.HooksInstalled, __ATOMIC_ACQUIRE) != 0) {
    return;
  }
  UrlClass = objc_getClass("NSURL");
  SaClass = objc_getClass("SASupport");
  StClass = objc_getClass("STStorageDiskMonitor");
  AboutClass = objc_getClass("PSGAboutDataSource");
  SaVolumeClass = objc_getClass("SAVolumeSizer");
  SaSizerClass = objc_getClass("SAAppSizer");

  if (UrlClass != Nil) {
    NxInstallClassHook(UrlClass, "fileURLWithPath:isDirectory:",
                       (IMP)NxUrlPathClass, &gHooks.UrlPathClass, "@:");
    NxInstallInstanceHook(UrlClass, "initWithPath:isDirectory:",
                          (IMP)NxUrlPathInstance, &gHooks.UrlPathInstance, "@:");
  }
  if (SaClass != Nil) {
    NxInstallClassHook(SaClass, "getDiskCapacity", (IMP)NxSaCapacity,
                       &gHooks.SaCapacity, "qQ");
    NxInstallClassHook(SaClass, "getDiskUsed", (IMP)NxSaUsed, &gHooks.SaUsed,
                       "qQ");
  }
  if (StClass != Nil) {
    NxInstallInstanceHook(StClass, "deviceSize", (IMP)NxStDeviceSize,
                          &gHooks.StDeviceSize, "qQ");
    NxInstallInstanceHook(StClass, "storageSpace", (IMP)NxStStorageSpace,
                          &gHooks.StStorageSpace, "@:");
  }
  if (AboutClass != Nil) {
    NxInstallInstanceHook(AboutClass, "deviceName:", (IMP)NxAboutDeviceName,
                          &gHooks.AboutDeviceName, "@:");
  }
  if (SaVolumeClass != Nil) {
    NxInstallClassHook(SaVolumeClass,
                       "computeSizeOfVolumeAtURL:options:completionHandler:",
                       (IMP)NxSaVolumeOptions, &gHooks.SaVolumeOptions, "v");
    NxInstallClassHook(SaVolumeClass,
                       "computeSizeOfVolumeAtURL:completionHandler:",
                       (IMP)NxSaVolumeSimple, &gHooks.SaVolumeSimple, "v");
  }
  if (SaSizerClass != Nil) {
    NxInstallInstanceHook(SaSizerClass,
                          "startObservingWithScanOptions:updateHandler:",
                          (IMP)NxSaSizerOptions, &gHooks.SaSizerOptions, "v");
    NxInstallInstanceHook(SaSizerClass,
                          "startObservingWithUpdateHandler:",
                          (IMP)NxSaSizerSimple, &gHooks.SaSizerSimple, "v");
  }

  __atomic_store_n(
      &gHooks.HooksInstalled,
      (gHooks.SaCapacity != NULL && gHooks.SaUsed != NULL &&
       gHooks.StDeviceSize != NULL && gHooks.StStorageSpace != NULL &&
       gHooks.AboutDeviceName != NULL &&
       (gHooks.SaVolumeOptions != NULL || gHooks.SaVolumeSimple != NULL) &&
       (gHooks.SaSizerOptions != NULL || gHooks.SaSizerSimple != NULL)) ? 1 : 0,
      __ATOMIC_RELEASE);
  fprintf(stderr,
          "[nx769j-settings] installed url=%d/%d sa=%d/%d volume=%d/%d "
          "sizer=%d/%d storage=%d/%d about=%d\n",
          gHooks.UrlPathClass != NULL, gHooks.UrlPathInstance != NULL,
          gHooks.SaCapacity != NULL, gHooks.SaUsed != NULL,
          gHooks.SaVolumeOptions != NULL, gHooks.SaVolumeSimple != NULL,
          gHooks.SaSizerOptions != NULL, gHooks.SaSizerSimple != NULL,
          gHooks.StDeviceSize != NULL, gHooks.StStorageSpace != NULL,
          gHooks.AboutDeviceName != NULL);
}

static void NxScheduleInstall(void) {
  if (__atomic_exchange_n(&gInstallScheduled, 1, __ATOMIC_ACQ_REL) != 0) {
    return;
  }
  dispatch_async(dispatch_get_main_queue(), ^{
    __atomic_store_n(&gInstallScheduled, 0, __ATOMIC_RELEASE);
    NxInstallHooks();
  });
}

static void NxImageAdded(const struct mach_header *Header, intptr_t Slide) {
  (void)Header;
  (void)Slide;
  if (gTargetProcess &&
      __atomic_load_n(&gHooks.HooksInstalled, __ATOMIC_ACQUIRE) == 0) {
    NxScheduleInstall();
  }
}

__attribute__((constructor)) static void Nx769jSettingsCompatInit(void) {
  const char *Name = getprogname();
  gTargetProcess = Name != NULL && strcmp(Name, "Preferences") == 0;
  if (!gTargetProcess) {
    return;
  }
  NxLog("loaded in Preferences");
  NxScheduleInstall();
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 2 * NSEC_PER_SEC),
                 dispatch_get_main_queue(), ^{
                   NxInstallHooks();
                 });
  _dyld_register_func_for_add_image(NxImageAdded);
}

#endif

