// SPDX-License-Identifier: BSD-2-Clause-Patent
// At the normal XNU fast-path selection point, with the object locked.
// The full-object helper uses absolute page indices. Never select it for
// a prefix. Only the first UPL of the exact unpublished BO is eligible.
#if !defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1 || NX769J_GPU_BO_PREFIX != 1
#error "The BO prefix requires the NX769J Resident I/O path"
#endif
if (!fast_path_empty_req && !fast_path_full_req &&
    PAGE_SIZE == 4096 && MAX_UPL_SIZE_BYTES == (64UL << 20) &&
    size == MAX_UPL_SIZE_BYTES && size == original_size &&
    offset == 0 && original_offset == 0 &&
    cntrl_flags == (UPL_SET_IO_WIRE | UPL_SET_LITE) &&
    user_page_list && page_list_count && *page_list_count == 16384 &&
    (uint64_t)vm_page_free_count >= (uint64_t)vm_page_free_target + 20992 &&
    need_pl_req_end && object != compressor_object && !is_kernel_object(object) &&
    object->alive && !object->terminating && object->internal && !object->private &&
    !object->phys_contiguous && !object->blocked_access && !object->code_signed &&
    object->vo_size == (82ULL << 20) && object->purgable == VM_PURGABLE_DENY &&
    object->copy_strategy == MEMORY_OBJECT_COPY_NONE && object->true_share &&
    !object->resident_page_count && !object->wired_page_count &&
    !object->vo_copy && !object->pager && !object->pager_created &&
    !object->shadow && !object->paging_offset &&
    HAS_DEFAULT_CACHEABILITY(object->wimg_bits & VM_WIMG_MASK) &&
    nx769j_bo_claim_prefix(upl_ptr, user_page_list, page_list_count)) {
	vm_object_lock_assert_exclusive(object);
	fast_path_empty_req = TRUE;
	set_cache_attr_needed = TRUE;
}
