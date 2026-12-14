#ifndef LEONIDA_GPS_OUTPUT_H
#define LEONIDA_GPS_OUTPUT_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
enum { GPS_WAITING, GPS_TRACKING, GPS_PAUSED };
enum { GPS_HEADING=1, GPS_WAYPOINT=2, GPS_SPEED=4, GPS_WANTED=8, GPS_MISSION_WAYPOINT=16 };
/* One writer on the game's update thread. Coordinates in Leonida metres,
   heading clockwise from north, vehicle speed in metres per second. */
typedef struct {
    uint32_t status, fields;
    double x, y, z, heading, waypoint_x, waypoint_y, speed;
    uint32_t vehicle_session, wanted_level, presenter_xid;
    uint32_t waypoint_observation; /* Local standalone reader diagnostics, never sent to the map. */
    double mission_x, mission_y;
} LeonidaGpsFix;
/* Returns 1 after publishing, 2 for a coalesced tick, 0 if unavailable.
   The desktop provisions the private directory. No network or game SDK. */
int leonida_gps_publish(const LeonidaGpsFix *fix);
#ifdef __cplusplus
}
#endif
#endif
