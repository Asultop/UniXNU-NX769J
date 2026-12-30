// SPDX-License-Identifier: BSD-2-Clause-Patent
// HoujiDpu10Backend.cpp, inside its C linkage block. Never take the
// producer mutex or access MMIO from the worker's copy loop.
static uint64_t previewCounter=0, previewTicket=0;

bool houji_dpu10_preview_check(const native_dpu::SurfaceKey *slot,
        const IOMemoryDescriptor *desc,DpuPreview *proof,bool begin) {
    if(!slot || !desc || !proof || !gScanoutLock || !gUbwcLock ||
       !gDpu.started || !gDpu.mmio || !gDpu.confirmAbs || gDpu.pending ||
       !gDpu.pipeUbwcActive || !gDpu.shown.ubwc.active ||
       gDpu.shown.iova!=slot->iova || !validKey(*slot) ||
       !__atomic_load_n(&gDpu.ubwcReady,__ATOMIC_ACQUIRE))return false;
    uint32_t frame=UINT32_MAX;
    if(!observe(gDpu.shown,frame,false))return false;
    const auto key=withSerial(*slot);
    if(!key.mappingSerial || (proof->serial && proof->serial!=key.mappingSerial))return false;
    RegistryGuard registry;
    for(const auto &e:gUbwcEntries) {
        if(e.physical!=slot->anchorPa)continue;
        if(!e.owner || !e.generation || e.pending || e.compDesc!=desc || e.compPa!=slot->first ||
           e.totalBytes!=gDpu.shown.ubwc.totalBytes || e.pixelOffset!=gDpu.shown.ubwc.pixelOffset ||
           e.pixelPitch!=gDpu.shown.ubwc.pixelPitch || e.flagPitch!=gDpu.shown.ubwc.flagPitch ||
           (proof->serial && (proof->owner!=e.owner || proof->generation!=e.generation)))return false;
        KeyGuard guard;
        if(gLive.mappingSerial!=key.mappingSerial || gLive.first!=key.first ||
           gLive.middle!=key.middle || gLive.last!=key.last || gLive.anchorPa!=key.anchorPa ||
           gLive.iova!=key.iova || gLive.pages!=key.pages || gStaged.first || gReserved.first)
            return false;
        if(begin) {
            if(gPreview.first || previewTicket || previewCounter==UINT64_MAX)return false;
            gPreview=gLive;
            previewTicket=++previewCounter;
            *proof={key.mappingSerial,e.owner,e.generation,previewTicket};
        } else if(proof->ticket && proof->ticket!=previewTicket)return false;
        return true;
    }
    return false;
}

bool houji_dpu10_preview_current(const DpuPreview *proof) {
    if(!proof || !proof->ticket || !gScanoutLock)return false;
    KeyGuard guard;
    return previewTicket==proof->ticket && gPreview.mappingSerial==proof->serial &&
        gLive.mappingSerial==proof->serial && !gStaged.first && !gReserved.first;
}

bool houji_dpu10_preview_end(const DpuPreview *proof) {
    if(!proof || !proof->ticket || !gScanoutLock)return false;
    bool wake=false;
    {
        KeyGuard guard;
        if(previewTicket!=proof->ticket || !gPreview.first || gPreview.mappingSerial!=proof->serial)
            return false;
        wake=gLive.mappingSerial!=proof->serial && gStaged.mappingSerial!=proof->serial &&
             gReserved.mappingSerial!=proof->serial;
        gPreview={};
        previewTicket=0;
    }
    if(wake)native_adreno_scanout_released();
    return true;
}
