#ifndef ROLLOUT_LIVE_PROTOCOL_H
#define ROLLOUT_LIVE_PROTOCOL_H

enum live_operation { LIVE_APPEND = 1, LIVE_ENABLE_FORMAT_2 };
enum { LIVE_MAX_RECORD = 8, LIVE_UNSUPPORTED_FORMAT = 3 };

struct live_request {
    enum live_operation operation;
    int id;
};

#endif
