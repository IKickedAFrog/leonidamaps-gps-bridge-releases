/* Leonida Maps' standalone telemetry mod for stock LarpCity, game build 1.0.2.1.
   The stock mod loader owns this DLL for the process lifetime. All observations
   are data reads in this process. There is no script host or native dispatcher. */
#include <windows.h>
#include <stdint.h>
#include <stdbool.h>
#include <math.h>
#include <string.h>
#include "gps_output.h"

#define TITLE_MODULE L"larp-image-b99f876b74d4a77f.dll"
enum {
    LOCAL_PLAYER = 0x0ab56e38, WAYPOINT_MANAGER = 0x074fc268,
    USER_PAUSE = 0x0abbe2e0, MENU_PAUSE = 0x0abbe2e1, SYSTEM_PAUSE = 0x07446278,
    PED_COMPONENT_STRIDE = 0x0abbeecc, PED_COMPONENT_MAP = 0x0abbeed8, PED_COMPONENT_POOLS = 0x0abbeee8,
    GPS_ROUTE_ROOT = 0x07bc7e88, GPS_ROUTE_SLOTS = 0x30, GPS_ROUTE_STRIDE = 0x2fb90,
    GPS_ROUTE_COUNT = 0x10, GPS_ROUTE_ACTIVE = 0x2fa48, GPS_ROUTE_PUBLISHED = 0x2fae2,
    GPS_ROUTE_TARGET = 0x2fb00, GPS_MANUAL_SLOT = 0, GPS_MISSION_SLOT = 1
};

typedef struct {
    float right[4], forward[4], up[4], local[3];
    int16_t sector_x, sector_y;
} Transform;
_Static_assert(sizeof(Transform) == 64, "Unexpected transform layout");

typedef struct {
    uintptr_t car;
    unsigned session;
    ULONGLONG last_position_at;
    double x, y, z;
} Motion;

/* The game can free an entity while the sampling thread is running. A failed
   same-process copy drops the reading instead of dereferencing a stale entity. */
static bool copy_field(uintptr_t object, size_t offset, void *out, size_t size) {
    if (object < 65536 || object > (uintptr_t)INTPTR_MAX - offset - size) return false;
    SIZE_T copied = 0;
    return ReadProcessMemory(GetCurrentProcess(), (const void *)(object + offset),
                             out, size, &copied) && copied == size;
}

static uintptr_t pointer_field(uintptr_t object, size_t offset) {
    uintptr_t value = 0;
    return copy_field(object, offset, &value, sizeof value) ? value : 0;
}

static bool is_entity(uintptr_t entity, unsigned char expected) {
    unsigned char type;
    return copy_field(entity, 0x30, &type, sizeof type) && type == expected;
}

static double dot(const float a[4], const float b[4]) {
    return (double)a[0]*b[0] + (double)a[1]*b[1] + (double)a[2]*b[2];
}

static bool player_position(uintptr_t ped, LeonidaGpsFix *fix) {
    Transform t;
    if (!is_entity(ped, 3) || !copy_field(ped, 0x40, &t, sizeof t)) return false;
    const float *axes[] = {t.right, t.forward, t.up};
    for (unsigned i = 0; i < 3; i++) {
        double length = dot(axes[i], axes[i]);
        if (!isfinite(length) || fabs(length - 1) > 0.2 || !isfinite(t.local[i])) return false;
        for (unsigned j = 0; j < i; j++)
            if (fabs(dot(axes[i], axes[j])) > 0.12) return false;
    }
    fix->x = t.sector_x * 32.0 + t.local[0];
    fix->y = t.sector_y * 32.0 + t.local[1];
    fix->z = t.local[2];
    if (fabs(fix->x) > 100000 || fabs(fix->y) > 100000 || fabs(fix->z) > 100000) return false;
    if (hypot(t.forward[0], t.forward[1]) > 0.01) {
        fix->heading = fmod(atan2(t.forward[0], t.forward[1]) * 57.295779513 + 360, 360);
        fix->fields |= GPS_HEADING;
    }
    return true;
}

static uintptr_t gps_route_slots(uintptr_t title) {
    return pointer_field(pointer_field(title, GPS_ROUTE_ROOT), GPS_ROUTE_SLOTS);
}

static bool published_route_target(uintptr_t title, unsigned slot, bool require_active, float xy[2]) {
    uintptr_t slots = gps_route_slots(title);
    size_t offset = (size_t)slot * GPS_ROUTE_STRIDE;
    if (!slots || slots > (uintptr_t)INTPTR_MAX - offset) return false;
    uintptr_t route = slots + offset;
    unsigned char published, still_published, active, still_active;
    int32_t count, still_count;
    float confirmed[2];
    return (!require_active || (copy_field(route, GPS_ROUTE_ACTIVE, &active, sizeof active) && active == 1)) &&
           copy_field(route, GPS_ROUTE_PUBLISHED, &published, sizeof published) && published == 1 &&
           copy_field(route, GPS_ROUTE_COUNT, &count, sizeof count) && count >= 2 && count <= 2559 &&
           copy_field(route, GPS_ROUTE_TARGET, xy, sizeof confirmed) &&
           isfinite(xy[0]) && isfinite(xy[1]) && fabsf(xy[0]) <= 50000 && fabsf(xy[1]) <= 50000 &&
           copy_field(route, GPS_ROUTE_TARGET, confirmed, sizeof confirmed) &&
           memcmp(xy, confirmed, sizeof confirmed) == 0 &&
           copy_field(route, GPS_ROUTE_COUNT, &still_count, sizeof still_count) && still_count == count &&
           copy_field(route, GPS_ROUTE_PUBLISHED, &still_published, sizeof still_published) &&
           still_published == 1 &&
           (!require_active || (copy_field(route, GPS_ROUTE_ACTIVE, &still_active, sizeof still_active) &&
                               still_active == 1)) &&
           slots == gps_route_slots(title);
}

static void waypoint(uintptr_t title, LeonidaGpsFix *fix) {
    uintptr_t manager = pointer_field(title, WAYPOINT_MANAGER);
    /* The manager can retain its XY after clearing a pin. Use the selected
       blip's actual coordinate object first, and check its identity again
       after sampling. Attached entities do not have a fixed destination. */
    struct { uintptr_t marker; uint32_t target; float x, y; } selected;
    if (!copy_field(manager, 8, &selected, sizeof selected)) return;
    fix->waypoint_observation = 1;
    unsigned char flags[3] = {0};
    if (!copy_field(manager, 0x2c, flags, sizeof flags)) return;
    if (flags[2]) fix->waypoint_observation |= 2;
    if (!selected.marker) return;
    fix->waypoint_observation |= 4;
    if (flags[0]) fix->waypoint_observation |= 8;
    uintptr_t location = pointer_field(selected.marker, 0xb0);
    if (location) fix->waypoint_observation |= 16;
    float xy[2] = {selected.x, selected.y};
    if (pointer_field(location, 0) == title + 0x066e0090) {
        if (!copy_field(location, 0x10, xy, sizeof xy)) return;
        fix->waypoint_observation |= 32;
    } else if (flags[0]) {
        // Some selected blips do not expose a fixed-coordinate object. When
        // the game publishes a route for the manual pin, use its destination.
        if (!published_route_target(title, GPS_MANUAL_SLOT, true, xy)) return;
        fix->waypoint_observation |= 64;
    }
    if (!isfinite(xy[0]) || !isfinite(xy[1]) || fabs(xy[0]) > 100000 || fabs(xy[1]) > 100000 ||
        selected.marker != pointer_field(manager, 8) || manager != pointer_field(title, WAYPOINT_MANAGER)) return;
    fix->waypoint_x = xy[0];
    fix->waypoint_y = xy[1];
    fix->fields |= GPS_WAYPOINT;
}

static void mission_waypoint(uintptr_t title, LeonidaGpsFix *fix) {
    float xy[2];
    /* Slot 1 carries the scripted GPS route. Its published input target is
       the objective location even when the last road point is metres away. */
    if (!published_route_target(title, GPS_MISSION_SLOT, false, xy)) return;
    fix->mission_x = xy[0];
    fix->mission_y = xy[1];
    fix->fields |= GPS_MISSION_WAYPOINT;
}

/* Only the local character's vehicle and law components are consulted. */
static uintptr_t ped_component(uintptr_t title, uint32_t handle, unsigned id, size_t minimum) {
    uint32_t stride;
    if ((handle & 0x3e0000) != 0x60000 || (handle & 0x1ffff) == 0x1ffff ||
        !copy_field(title, PED_COMPONENT_STRIDE, &stride, sizeof stride) || stride > 512 || id >= stride) return 0;
    size_t index = (handle & 0x1ffff) * (size_t)stride + id;
    uint16_t slot;
    uintptr_t map = pointer_field(title, PED_COMPONENT_MAP);
    if (!copy_field(map, index * sizeof slot, &slot, sizeof slot) || slot == UINT16_MAX) return 0;
    struct { uintptr_t first; uint64_t size; } pool;
    uintptr_t pools = pointer_field(title, PED_COMPONENT_POOLS);
    if (!copy_field(pools, id * sizeof pool, &pool, sizeof pool) || pool.size < minimum ||
        pool.size > 0x100000 || pool.first < 65536 || pool.first > INTPTR_MAX - slot * pool.size) return 0;
    return pool.first + slot * pool.size;
}

static uintptr_t occupied_car(uintptr_t title, uint32_t handle) {
    uint32_t flags;
    uintptr_t comp = ped_component(title, handle, 0x47, 0x8a0);
    if (copy_field(comp, 0x10, &flags, sizeof flags) && (flags & 0x20)) {
        uintptr_t car = pointer_field(comp, 0x898);
        if (is_entity(car, 2)) return car;
    }
    comp = ped_component(title, handle, 0x46, 0xdb3);
    unsigned char active;
    if (copy_field(comp, 0xdb2, &active, 1) && (active & 1)) {
        uintptr_t car = pointer_field(comp, 0xda0);
        if (is_entity(car, 2)) return car;
    }
    return 0;
}

static void vehicle_motion(Motion *m, uintptr_t car, ULONGLONG now, LeonidaGpsFix *fix) {
    if (car && m->car != car) ++m->session;
    if (car) {
        fix->vehicle_session = m->session;
        ULONGLONG dt = now - m->last_position_at;
        if (m->car == car && m->last_position_at && dt >= 50 && dt <= 500 && fix->status == GPS_TRACKING) {
            double speed = hypot(hypot(fix->x - m->x, fix->y - m->y), fix->z - m->z) * 1000 / dt;
            if (speed <= 300) { fix->speed = speed; fix->fields |= GPS_SPEED; }
        }
    }
    m->x = fix->x; m->y = fix->y; m->z = fix->z;
    m->last_position_at = fix->status == GPS_TRACKING ? now : 0;
    m->car = car;
}

static LeonidaGpsFix observe(uintptr_t title, Motion *motion, ULONGLONG now) {
    LeonidaGpsFix fix = {0};
    uintptr_t ped = pointer_field(title, LOCAL_PLAYER);
    if (!player_position(ped, &fix)) {
        motion->car = 0; motion->last_position_at = 0;
        return (LeonidaGpsFix){0};
    }
    unsigned char pause[2] = {0}, system_pause = 0;
    copy_field(title, USER_PAUSE, pause, sizeof pause);
    copy_field(title, SYSTEM_PAUSE, &system_pause, 1);
    fix.status = pause[0] || pause[1] || system_pause ? GPS_PAUSED : GPS_TRACKING;
    waypoint(title, &fix);
    mission_waypoint(title, &fix);
    uint32_t handle = 0, wanted;
    copy_field(ped, 0x9c, &handle, sizeof handle);
    uintptr_t law = ped_component(title, handle, 0x4a, 0x5f30);
    if (copy_field(law, 0x5f2c, &wanted, sizeof wanted) && wanted <= 6) {
        fix.fields |= GPS_WANTED;
        fix.wanted_level = wanted;
    }
    vehicle_motion(motion, occupied_car(title, handle), now, &fix);
    if (pointer_field(title, LOCAL_PLAYER) != ped) {
        motion->car = 0; motion->last_position_at = 0;
        return (LeonidaGpsFix){0};
    }
    return fix;
}

#ifndef LEONIDA_READER_TEST
static BOOL CALLBACK presenter(HWND window, LPARAM result) {
    DWORD pid = 0;
    GetWindowThreadProcessId(window, &pid);
    if (pid == GetCurrentProcessId() && IsWindowVisible(window)) {
        RECT area;
        HANDLE xid = GetPropW(window, L"__wine_x11_whole_window");
        if (xid && GetClientRect(window, &area) && area.right >= 320 && area.bottom >= 200) {
            *(uint32_t *)result = (uint32_t)(uintptr_t)xid;
            return FALSE;
        }
    }
    return TRUE;
}

static DWORD WINAPI track(void *unused) {
    (void)unused;
    HMODULE title = NULL;
    while (!GetModuleHandleExW(0, TITLE_MODULE, &title)) Sleep(1000);
    Motion motion = {0};
    ULONGLONG next_window = 0;
    uint32_t xid = 0;
    for (;;) {
        ULONGLONG now = GetTickCount64();
        LeonidaGpsFix fix = observe((uintptr_t)title, &motion, now);
        if (now >= next_window) {
            xid = 0;
            EnumWindows(presenter, (LPARAM)&xid);
            next_window = now + 5000;
        }
        fix.presenter_xid = xid;
        leonida_gps_publish(&fix);
        Sleep(100);
    }
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, void *reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(instance);
        HANDLE worker = CreateThread(NULL, 0, track, NULL, 0, NULL);
        if (!worker) return FALSE;
        CloseHandle(worker);
    }
    return TRUE;
}
#endif
