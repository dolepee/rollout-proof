#ifndef ROLLOUT_PARCEL_PROTOCOL_H
#define ROLLOUT_PARCEL_PROTOCOL_H

enum operation { CAPABILITIES, DISPATCH };
enum lane { DISPATCH_LANE = 1 };

struct parcel_request {
    int wire_version;
    int parcel;
    enum operation operation;
};

struct lane_event {
    int parcel;
    enum lane lane;
};

#endif
