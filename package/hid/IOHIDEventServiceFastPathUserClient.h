#ifndef _IOKIT_IOHIDEVENTSERVICEFASTPATHUSERCLIENT_H
#define _IOKIT_IOHIDEVENTSERVICEFASTPATHUSERCLIENT_H

/* 24A446 IOHIDFamily newUserClient compares the regular client type with
 * 'esuc' and the Fast Path type with 2. The public 2238 drop omits this
 * header and source. */

#define kIOHIDEventServiceFastPathUserClientType 2

#ifdef KERNEL
#include <IOKit/IOUserClient.h>

class IOHIDEventServiceFastPathUserClient : public IOUserClient
{
    OSDeclareDefaultStructors(IOHIDEventServiceFastPathUserClient)
};

#endif /* KERNEL */

#endif /* !_IOKIT_IOHIDEVENTSERVICEFASTPATHUSERCLIENT_H */
