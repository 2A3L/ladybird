/*
 * Copyright (c) 2026-present, the Ladybird developers.
 *
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <LibGC/HeapRegion.h>

namespace GC::Detail {

// Register once before any ordinary static initialization in the image that includes LibJSObjects.
[[gnu::init_priority(101), gnu::visibility("hidden")]] HeapRegionBaseCopy heap_region_base_copy;

}
