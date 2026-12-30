// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

// Immutable wire snapshots keep libkern collections private to one request.
// All reads and writes to a published pointer use the corresponding lock.
namespace nx_values {
constexpr uint32_t maxBytes = 64u << 10, maxKeys = 128, maxItems = 512;
constexpr uint32_t budget = 16u << 20;
static uint32_t charged, workers;

struct Admission {
	bool ok;
	Admission() : ok(__atomic_add_fetch(&workers, 1u, __ATOMIC_RELAXED) <= 16) {}
	~Admission() { __atomic_sub_fetch(&workers, 1u, __ATOMIC_RELAXED); }
	Admission(const Admission &) = delete;
	Admission &operator=(const Admission &) = delete;
};

struct Blob {
	uint32_t refs, length;
	uint8_t *wire() { return reinterpret_cast<uint8_t *>(this + 1); }
	void retain() { __atomic_add_fetch(&refs, 1u, __ATOMIC_RELAXED); }
	void release() {
		if (__atomic_sub_fetch(&refs, 1u, __ATOMIC_ACQ_REL)) return;
		const unsigned n = sizeof(Blob) + length;
		IOFreeData(this, n);
		__atomic_sub_fetch(&charged, n, __ATOMIC_RELAXED);
	}
	static Blob *make(const void *data, unsigned size) {
		if (size > maxBytes - 12) return nullptr;
		const unsigned cost = sizeof(Blob) + 12 + size;
		if (__atomic_add_fetch(&charged, cost, __ATOMIC_RELAXED) <= budget) {
			auto *b = static_cast<Blob *>(IOMallocData(cost));
			if (b) {
				b->refs = 1;
				b->length = 12 + size;
				bzero(b->wire(), 12);
				memcpy(b->wire() + 12, data, size);
				return b;
			}
		}
		__atomic_sub_fetch(&charged, cost, __ATOMIC_RELAXED);
		return nullptr;
	}
};

// Only accept complete bounded IOCFSerialize binary trees. Never pass a
// capacity derived from an unchecked wire count to OSUnserializeBinary.
// A reference can reuse a previous leaf but cannot form a collection cycle.
static bool validate(const uint8_t *p, unsigned n, uint32_t root)
{
	if (n < 8 || n > maxBytes - 12 || (n & 3) ||
	    memcmp(p, kOSSerializeBinarySignature, 4)) return false;
	struct Level { unsigned left; bool dict; };
	Level stack[9] = {{1, false}};
	uint8_t leaves[maxItems];
	unsigned depth = 0, objects = 0, items = 0, offset = 4;
	while (stack[0].left || depth) {
		if (!stack[depth].left) { --depth; continue; }
		if (n - offset < 4 || ++items > maxItems) return false;
		uint32_t word;
		memcpy(&word, p + offset, 4);
		offset += 4;
		const uint32_t type = word & kOSSerializeTypeMask;
		const unsigned len = word & kOSSerializeDataMask;
		const bool key = stack[depth].dict && !(stack[depth].left & 1);
		if ((!depth && type != root) ||
		    !!(word & kOSSerializeEndCollecton) != (--stack[depth].left == 0)) return false;
		if (type == kOSSerializeObject) {
			if (len >= objects || !leaves[len] || (key && leaves[len] != 2)) return false;
			continue;
		}
		const unsigned ref = objects++;
		leaves[ref] = 1;
		if (key && type != kOSSerializeSymbol && type != kOSSerializeString) return false;
		unsigned bytes = 0;
		switch (type) {
		case kOSSerializeDictionary:
		case kOSSerializeSet:
		case kOSSerializeArray:
			if (depth == 8 || len > maxKeys) return false;
			leaves[ref] = 0;
			stack[++depth] = {type == kOSSerializeDictionary ? 2 * len : len,
			    type == kOSSerializeDictionary};
			continue;
		case kOSSerializeNumber:
			if (len != 8 && len != 16 && len != 32 && len != 64 && len != 31 && len != 63) return false;
			bytes = 8;
			break;
		case kOSSerializeBoolean:
			if (len > 1) return false;
			break;
		case kOSSerializeString:
		case kOSSerializeSymbol: {
			const bool symbol = type == kOSSerializeSymbol;
			if (len > n - offset || (symbol && (!len || p[offset + len - 1]))) return false;
			const unsigned chars = len - unsigned(symbol);
			if (memchr(p + offset, 0, chars)) return false;
			if (chars && chars <= 255) leaves[ref] = 2;
			if (key && leaves[ref] != 2) return false;
			bytes = len;
			break;
		}
		case kOSSerializeData:
			bytes = len;
			break;
		default:
			return false;
		}
		bytes = (bytes + 3u) & ~3u;
		if (bytes > n - offset) return false;
		offset += bytes;
	}
	return offset == n;
}

static OSObject *decode(const uint8_t *p, unsigned n, uint32_t type)
{
	if (!validate(p, n, type)) return nullptr;
	return OSUnserializeBinary(reinterpret_cast<const char *>(p), n, static_cast<OSString **>(nullptr));
}

static bool keyOK(const OSString *key)
{
	return key && key->getLength() && key->getLength() <= 255;
}

// Match the framework's remove-all behavior. The input dictionary is
// private to this update. Never publish a partial result on failure.
static IOReturn clearMutable(OSDictionary *dict)
{
	OSObject *name = dict->getObject("IOSurfaceName");
	OSObject *creation = dict->getObject("CreationProperties");
	if (name) name->retain();
	if (creation) creation->retain();
	dict->flushCollection();
	const bool ok = (!name || dict->setObject("IOSurfaceName", name)) &&
	    (!creation || dict->setObject("CreationProperties", creation));
	if (creation) creation->release();
	if (name) name->release();
	return ok ? kIOReturnSuccess : kIOReturnNoMemory;
}

static IOReturn apply(OSDictionary *dict, unsigned selector, const uint8_t *data, unsigned n)
{
	if (selector == 11) {
		if (!n || n > 256 || data[n-1] || memchr(data, 0, n-1)) return kIOReturnBadArgument;
		if (n == 1) return clearMutable(dict);
		const char *key = reinterpret_cast<const char *>(data);
		if (strcmp(key, "IOSurfaceName") && strcmp(key, "CreationProperties"))
			dict->removeObject(key);
		return kIOReturnSuccess;
	}
	if (selector == 8 && !data) return kIOReturnSuccess;
	OSObject *object = decode(data, n, kOSSerializeArray);
	auto *list = OSDynamicCast(OSArray, object);
	IOReturn status = kIOReturnBadArgument;
	if (list && selector == 9 && list->getCount() == 2) {
		auto *key = OSDynamicCast(OSString, list->getObject(1));
		if (keyOK(key)) {
			status = key->isEqualTo("CreationProperties") || dict->setObject(key, list->getObject(0))
			    ? kIOReturnSuccess : kIOReturnNoMemory;
		}
	} else if (list && selector == 9 && list->getCount() == 1) {
		auto *batch = OSDynamicCast(OSDictionary, list->getObject(0));
		if (batch) {
			batch->removeObject("CreationProperties");
			status = dict->merge(batch) ? kIOReturnSuccess : kIOReturnNoMemory;
		}
	} else if (list && (selector == 54 || selector == 8)) {
		status = kIOReturnSuccess;
		for (unsigned i = 0; i < list->getCount(); ++i) {
			auto *key = OSDynamicCast(OSString, list->getObject(i));
			if (!keyOK(key)) { status = kIOReturnBadArgument; break; }
			// Trap 8 uses the registered set, unlike selector 11.
			if (selector == 8) dict->removeObject(key);
		}
	}
	if (object) object->release();
	return status;
}

// Build a replacement off the shared lock. Any error discards all changes.
static IOReturn replace(Blob *old, unsigned selector, const uint8_t *data, unsigned n, Blob **out)
{
	OSObject *object = old ? decode(old->wire() + 12, old->length - 12, kOSSerializeDictionary)
	    : OSDictionary::withCapacity(4);
	OSDictionary *dict = OSDynamicCast(OSDictionary, object);
	if (!dict) {
		if (object) object->release();
		return kIOReturnNoMemory;
	}
	IOReturn status = apply(dict, selector, data, n);
	if (!status && dict->getCount() > maxKeys) status = kIOReturnNoSpace;
	// A zero size tells IOSurfaceClient to skip refreshing its local cache.
	// Keep a serialized empty dictionary after removing the last value so
	// other clients can consume the new seed and discard their old entries.
	if (!status && (old || dict->getCount())) {
		OSSerialize *serial = OSSerialize::binaryWithCapacity(256);
		if (!serial || !dict->serialize(serial)) status = kIOReturnNoMemory;
		else if (!validate(reinterpret_cast<const uint8_t *>(serial->text()),
		    serial->getLength(), kOSSerializeDictionary)) status = kIOReturnNoSpace;
		else if (!(*out = Blob::make(serial->text(), serial->getLength()))) status = kIOReturnNoMemory;
		if (serial) serial->release();
	}
	object->release();
	return status;
}
} // namespace nx_values
