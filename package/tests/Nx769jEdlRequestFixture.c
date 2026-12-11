/* Host check for the normal-console EDL request matcher. */
#include <assert.h>
#include <stdio.h>
#include "Nx769jEdlRequest.h"

static int feed(struct nx_edl_request_state *s, const char *text)
{
    int hits = 0;
    for (const char *p = text; *p; ++p) hits += nx_edl_request_byte(s, (unsigned char)*p);
    return hits;
}

int main(void)
{
    struct nx_edl_request_state s = {0, 0, 0};
    assert(feed(&s, "NX769J EDL PREPARE\n") == 1);
    assert(feed(&s, "NX769J EDL PREPARE\r\n") == 1);
    assert(feed(&s, "NX769J EDL PREPARE\nNX769J EDL PREPARE\n") == 2);
    assert(feed(&s, "garbage\nNX769J EDL PREPARE\n") == 1);
    /* A shorter, longer or differently cased line never matches. */
    assert(feed(&s, "NX769J EDL\n") == 0);
    assert(feed(&s, "NX769J EDL PREPAR\n") == 0);
    assert(feed(&s, "NX769J EDL PREPARED\n") == 0);
    assert(feed(&s, "nx769j edl prepare\n") == 0);
    assert(feed(&s, "\n") == 0);
    /* A write split across the terminator still fires on the newline. */
    assert(feed(&s, "NX769J EDL PREPARE") == 0);
    assert(feed(&s, "\n") == 1);
    assert(feed(&s, "\n") == 0);
    /* Binary noise in the same stream does not latch the matcher. */
    assert(feed(&s, "\x01\x02NX769J EDL PREPARE\n") == 0);
    /* A lone CR does not terminate the line, which is what the console sends. */
    assert(feed(&s, "NX769J EDL PREPARE\r") == 0);
    assert(feed(&s, "\n") == 1);
    printf("edl request matcher: matches on the exact line, ignores everything else\n");
    return 0;
}
