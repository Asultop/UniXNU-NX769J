// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exact DRV2 read set. Populate only from the board command database.
// Never convert a raw result into an owned rail or bandwidth vote.
#pragma once
#include "../battery/adsp/AdspBandwidth.h"
#include "../battery/adsp/ProxyPower.h"
#include "../Nx769jWifiBoard.h"

namespace nx_touch_readback {
struct Survey {
    static constexpr unsigned arcs = 3;
    static constexpr unsigned bcm = nx769j_power::AdspBandwidth::Count;
    static constexpr unsigned radio = sizeof(nx_radio::supplies)/sizeof(nx_radio::supplies[0]);
    static constexpr unsigned count = arcs + bcm + 2 * radio;
    static_assert(count == 27);
    uint32_t address[count]{}, first[count]{}, second[count]{};

    template<class Db>
    bool identify(Db &db) {
        using namespace nx769j_power;
        Resource cx{}, mx{}, xo{}, touch{};
        ProxyPlan plan{};
        if (!db.find("lcx.lvl\0",3,cx) || !db.find("lmx.lvl\0",3,mx) ||
            !db.find("xo.lvl\0\0",3,xo) || !db.find("ldob14\0\0",4,touch) ||
            touch.address != 0x41600 || !plan.resolve(cx,mx,xo) ||
            cx.address != 0x30030 || mx.address != 0x30040 || xo.address != 0x300d0 ||
            cx.count != 8 || mx.count != 5 || xo.count != 4 ||
            plan.cxIndex != 7 || plan.mxIndex != 4 || xo.levels[3] != 128) return false;
        address[0]=cx.address;
        address[1]=mx.address;
        address[2]=xo.address;
        for (unsigned i=0;i<bcm;++i) {
            const auto &e = AdspBandwidth::entries[i];
            Resource r{};
            BcmAux aux{};
            if (!db.find(e.name,5,r,&aux) || r.address!=e.address || aux.unit!=e.unit ||
                aux.width!=e.width || aux.vcd!=e.vcd) return false;
            address[arcs+i]=e.address;
        }
        for (unsigned i=0;i<radio;++i) {
            Resource r{};
            if (!db.find(nx_radio::supplies[i].key,4,r) || (r.address & 0xffff000fu)!=0x40000 ||
                r.address==touch.address) return false;
            address[arcs+bcm+2*i]=r.address;
            address[arcs+bcm+2*i+1]=r.address+4;
        }
        for (unsigned i=0;i<count;++i)
            for (unsigned j=0;j<i;++j) if (address[i]==address[j]) return false;
        return true;
    }

    // Each independent lookup keeps CmdDb's finite word budget. One global
    // lookup budget cannot cover 20 resources. No address comes from userland.
    struct Database {
        const volatile uint32_t *memory;
        bool find(const char (&key)[9],unsigned slave,nx769j_power::Resource &value,
                  nx769j_power::BcmAux *aux=nullptr) const {
            nx769j_power::CmdDb db{memory,0};
            return db.find(key,slave,value,aux);
        }
    };
    bool prepare(const volatile uint32_t *memory) {
        if (!memory) return false;
        Database db{memory};
        Survey repeat{};
        if (!identify(db) || !repeat.identify(db)) return false;
        for (unsigned i=0;i<count;++i) if (address[i]!=repeat.address[i]) return false;
        return true;
    }
};
}
