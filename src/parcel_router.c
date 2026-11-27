#include "parcel_protocol.h"
#include "process.h"

#include <errno.h>
#include <stdlib.h>
#include <sys/neutrino.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc != 3) {
        return EXIT_FAILURE;
    }
    int ready = atoi(argv[1]);
    int downstream = atoi(argv[2]);
    int channel = ChannelCreate(0);
    if (channel == -1 || !transfer_write(ready, &channel, sizeof(channel))) {
        return EXIT_FAILURE;
    }
    close(ready);
    for (;;) {
        struct parcel_request request;
        struct _msg_info info;
        rcvid_t client = MsgReceive(channel, &request, sizeof(request), &info);
        if (client == -1) {
            return EXIT_FAILURE;
        }
        if (client == 0) {
            continue;
        }
        if (info.srcmsglen != (ssize_t)sizeof(request)) {
            MsgError(client, EINVAL);
            continue;
        }
        if (request.operation == CAPABILITIES) {
            int version = ROUTER_VERSION;
            MsgReply(client, 0, &version, sizeof(version));
            continue;
        }
        if (request.operation != DISPATCH || request.wire_version != ROUTER_VERSION) {
            MsgError(client, EPROTONOSUPPORT);
            continue;
        }
        struct lane_event event = {request.parcel, DISPATCH_LANE};
        if (!transfer_write(downstream, &event, sizeof(event)) || MsgReply(client, 0, NULL, 0) == -1) {
            return EXIT_FAILURE;
        }
    }
}
