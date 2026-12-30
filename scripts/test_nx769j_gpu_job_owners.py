"""Check the fixed job owner and outcome counters without a GPU."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ROOT / 'package/gpu'
JOB_PATCH = ROOT / 'patches/drivers/Adreno740/nx769j-job-owners.patch'
CXX = next((path for cmd in ('c++', 'g++', 'clang++') if (path := shutil.which(cmd))), None)
FIXTURE = r'''
#include "GpuJobOwners.h"
#include <cassert>

static unsigned smpWakes;
extern "C" void nx769j_smp_wake(void) { ++smpWakes; }

int main()
{
    using nx769j_gpu::GpuJobOwners;
    GpuJobOwners owners;
    const auto springboard = GpuJobOwners::classify("SpringBoard");
    const auto backboardd = GpuJobOwners::classify("backboardd");
    const auto preferences = GpuJobOwners::classify("Preferences");
    const auto widgetDefault = GpuJobOwners::classify("WidgetRenderer_Default");
    const auto widgetHome = GpuJobOwners::classify("WidgetRenderer_Home");
    const auto weather = GpuJobOwners::classify("Weather");
    const auto weatherWidget = GpuJobOwners::classify("WeatherWidget");
    const auto calendarWidget = GpuJobOwners::classify("CalendarWidget");
    const auto posterBoard = GpuJobOwners::classify("PosterBoard");
    const auto posterExtension = GpuJobOwners::classify("CollectionsPoster");
    const auto posterProvider = GpuJobOwners::classify("AmbientPhotoFramePosterProvider");
    const auto vktest = GpuJobOwners::classify("vktest");
    const auto mtltest = GpuJobOwners::classify("mtltest");
    const auto unknown = GpuJobOwners::classify("backboardd-debug");
    assert(springboard == GpuJobOwners::SpringBoard && backboardd == GpuJobOwners::Backboardd);
    assert(preferences == GpuJobOwners::Preferences && widgetDefault == GpuJobOwners::WidgetDefault);
    assert(widgetHome == GpuJobOwners::WidgetHome && weather == GpuJobOwners::Weather);
    assert(weatherWidget == GpuJobOwners::WeatherWidget && calendarWidget == GpuJobOwners::CalendarWidget);
    // The full executable fits 24A446 p_name. A 16-character p_comm loses its suffix.
    static_assert(sizeof("CalendarWidgetExtension") <= 33);
    static_assert(sizeof("CalendarWidgetExtension") <= GpuJobOwners::ProcessNameBytes);
    const auto extension = GpuJobOwners::classify("CalendarWidgetExtension");
    assert(extension == calendarWidget);
    owners.note(extension, GpuJobOwners::Submitted, 237, 17);
    assert(owners.read(calendarWidget, GpuJobOwners::Submitted).pid == 237);
    for (const char *other : {"CalendarWidgetEx", "CalendarWidgetExten", "CalendarWidgetExtensio",
                              "CalendarWidgetExtension2", "XCalendarWidgetExtension", "calendarwidgetextension"})
        assert(GpuJobOwners::classify(other) == GpuJobOwners::Unknown);
    assert(posterBoard == GpuJobOwners::Poster && posterExtension == GpuJobOwners::Poster);
    assert(posterProvider == GpuJobOwners::Poster && unknown == GpuJobOwners::Unknown);
    assert(vktest == GpuJobOwners::VkTest && mtltest == GpuJobOwners::MtlTest);
    assert(GpuJobOwners::classify("") == GpuJobOwners::Count);
    for (const char *unmatched : {"backboard", "unknown", "com.apple.example"})
        assert(GpuJobOwners::classify(unmatched) == GpuJobOwners::Unknown);
    static_assert(GpuJobOwners::ProcessNameBytes > 22, "long process names must remain observable");

    owners.property(backboardd, false);
    owners.property(backboardd, true);
    owners.property(GpuJobOwners::Count, false);
    owners.driverReturn(backboardd, 1, 0xe00002c7, false);
    owners.driverReturn(backboardd, 0x4147, 0, false);
    owners.driverReturn(backboardd, 0x4147, 0xe00002d5, false);
    owners.driverReturn(mtltest, 0x4147, 0, true);
    owners.driverReturn(GpuJobOwners::Count, 0x4147, 0, true);
    owners.driverReturn(GpuJobOwners::Unknown, 0x4147, 0, true);
    const auto client = owners.discovery(backboardd);
    assert(client.nameReads == 1 && client.classReads == 1);
    assert(client.pluginRequests == 2 && !client.pluginCreated && client.lastPluginStatus == 0xe00002d5);
    assert(client.otherRequests == 1 && client.lastOtherType == 1);
    assert(owners.discovery(mtltest).pluginCreated == 1);
    assert(owners.discovery(GpuJobOwners::Unknown).pluginCreated == 1);
    assert(!owners.discovery(springboard).pluginRequests);
    assert(!owners.read(mtltest, GpuJobOwners::Submitted).count);

    owners.note(GpuJobOwners::Count, GpuJobOwners::Submitted, 3, 20);
    owners.note(backboardd, GpuJobOwners::Submitted, 55, 0); // no accepted fence
    owners.note(backboardd, GpuJobOwners::Submitted, 0, 20); // no process
    const auto absent = owners.read(backboardd, GpuJobOwners::Submitted);
    assert(!absent.count && !absent.pid && !absent.fence && !smpWakes);

    owners.note(backboardd, GpuJobOwners::Submitted, 61, 40);
    assert(owners.read(backboardd, GpuJobOwners::Submitted).count == 1 && smpWakes == 1);
    owners.note(backboardd, GpuJobOwners::Retired, 61, 40);
    assert(smpWakes == 1);

    owners.note(springboard, GpuJobOwners::Submitted, 71, 23);
    owners.note(springboard, GpuJobOwners::Dropped, 71, 23);
    owners.note(mtltest, GpuJobOwners::Submitted, 81, 24);
    owners.note(mtltest, GpuJobOwners::Retired, 81, 24);
    owners.note(preferences, GpuJobOwners::Submitted, 91, 30);
    owners.note(preferences, GpuJobOwners::Retired, 91, 30);
    owners.note(widgetDefault, GpuJobOwners::Submitted, 92, 31);
    owners.note(widgetDefault, GpuJobOwners::Retired, 92, 31);
    owners.note(posterBoard, GpuJobOwners::Submitted, 93, 32);
    owners.note(posterBoard, GpuJobOwners::Retired, 93, 32);
    owners.note(unknown, GpuJobOwners::Submitted, 94, 33);
    for (unsigned i = 0; i < 64; ++i) {
        owners.note(vktest, GpuJobOwners::Submitted, 100+i, 25+i);
        owners.note(vktest, GpuJobOwners::Retired, 100+i, 25+i);
    }
    const auto dropped = owners.read(springboard, GpuJobOwners::Dropped);
    assert(dropped.count == 1 && dropped.pid == 71 && dropped.fence == 23);
    assert(owners.read(springboard, GpuJobOwners::Retired).count == 0);
    assert(owners.read(mtltest, GpuJobOwners::Retired).count == 1);
    assert(owners.read(preferences, GpuJobOwners::Retired).count == 1);
    assert(owners.read(widgetDefault, GpuJobOwners::Retired).count == 1);
    assert(owners.read(posterBoard, GpuJobOwners::Retired).count == 1);
    assert(owners.read(unknown, GpuJobOwners::Submitted).count == 1);
    owners.note(backboardd, GpuJobOwners::Submitted, 62, 41);
    assert(smpWakes == 2);
    const auto last = owners.read(vktest, GpuJobOwners::Retired);
    assert(last.count == 64 && last.pid == 163 && last.fence == 88);
}
'''


class JobOwners(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++ compiler required')
    def test_ownership_and_outcome(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'owners.cpp'
            source.write_text('#include <initializer_list>\n' + FIXTURE, encoding='ascii')
            exe = Path(temp) / 'owners.exe'
            subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(INCLUDE),
                            str(source), '-o', str(exe)], check=True, timeout=30)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_driver_uses_full_process_name_buffer(self):
        patch = JOB_PATCH.read_text(encoding='utf-8')
        self.assertIn('char name[GpuJobOwners::ProcessNameBytes]{};', patch)
        self.assertNotIn('char name[20]{};', patch)


if __name__ == '__main__':
    unittest.main()
