#define _POSIX_C_SOURCE 200809L
#include "gps_output.h"
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#include <shlobj.h>
#include <wchar.h>
#else
#include <fcntl.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>
#include <time.h>
#endif

static int coordinate(double n) { return isfinite(n) && fabs(n) <= 100000; }

#ifdef _WIN32
#ifdef LEONIDA_STOCK_READER
#define SNAPSHOT_NAME L"stock-player.json"
#else
#define SNAPSHOT_NAME L"player.json"
#endif
static int handoff(const char *frame, size_t bytes) {
    wchar_t dir[4096], path[4200], tmp[4200];
    DWORD length=GetEnvironmentVariableW(L"LEONIDA_BRIDGE_DIR", dir, 4096);
    if (length >= 4096) return 0;
    if (!length) {
        if (GetProcAddress(GetModuleHandleW(L"ntdll.dll"),"wine_get_version")) {
            wchar_t home[3500];
            DWORD n=GetEnvironmentVariableW(L"WINEHOMEDIR",home,3500);
            if (n>4 && n<3500 && !wcsncmp(home,L"\\??\\",4)) {
                /* Wine supplies an NT name. Use its Win32 extended-path form. */
                home[1]=L'\\';
                if (swprintf(dir,4096,L"%ls\\.leonidamaps-gps",home)<0) return 0;
            } else {
                n=GetEnvironmentVariableW(L"HOME",home,3500);
                if (!n || n>=3500 || home[0]!=L'/') return 0;
                for (DWORD i=0;i<n;++i) if (home[i]==L'/') home[i]=L'\\';
                if (swprintf(dir,4096,L"Z:%ls\\.leonidamaps-gps",home)<0) return 0;
            }
        } else {
            wchar_t appdata[MAX_PATH];
            if (FAILED(SHGetFolderPathW(NULL,CSIDL_LOCAL_APPDATA,NULL,0,appdata))) return 0;
            if (swprintf(dir,4096,L"%ls\\LeonidaMapsGPS",appdata)<0) return 0;
        }
    }
    DWORD attrs=GetFileAttributesW(dir);
    if (attrs==INVALID_FILE_ATTRIBUTES || !(attrs&FILE_ATTRIBUTE_DIRECTORY) || (attrs&FILE_ATTRIBUTE_REPARSE_POINT)) return 0;
    if (swprintf(path,4200,L"%ls\\%ls",dir,SNAPSHOT_NAME)<0 ||
        swprintf(tmp,4200,L"%ls\\player-%lu-%llu.tmp",dir,GetCurrentProcessId(),GetTickCount64())<0) return 0;
    HANDLE file=CreateFileW(tmp,GENERIC_WRITE,0,NULL,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,NULL);
    if (file==INVALID_HANDLE_VALUE) return 0;
    DWORD count=0;
    int ok=WriteFile(file,frame,(DWORD)bytes,&count,NULL) && count==bytes;
    ok=CloseHandle(file) && ok && MoveFileExW(tmp,path,MOVEFILE_REPLACE_EXISTING);
    if (!ok) DeleteFileW(tmp);
    return ok;
}
static uint64_t milliseconds(void) { return GetTickCount64(); }
#else
static int handoff(const char *frame, size_t bytes) {
    const char *home=getenv("HOME");
    if (!home || home[0]!='/') return 0;
    int base=open(home,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    if (base<0) return 0;
    int dir=openat(base,".leonidamaps-gps",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    close(base);
    if (dir<0) return 0;
    struct stat info;
    int ok=0;
    if (fstat(dir,&info)==0 && info.st_uid==getuid() && !(info.st_mode&077)) {
        char tmp[64];
        snprintf(tmp,sizeof tmp,"player-%ld.tmp",(long)getpid());
        int file=openat(dir,tmp,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
        if (file>=0) {
            ok=write(file,frame,bytes)==(ssize_t)bytes;
            ok=close(file)==0 && ok && renameat(dir,tmp,dir,"player.json")==0;
            if (!ok) unlinkat(dir,tmp,0);
        }
    }
    close(dir);
    return ok;
}
static uint64_t milliseconds(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec*1000 + t.tv_nsec/1000000;
}
#endif

/* Fixed point JSON formatting also works when the host uses a decimal comma. */
static void decimal(char *out, size_t size, double n) {
    long value=lround(fabs(n)*1000);
    snprintf(out,size,"%s%ld.%03ld",n<0?"-":"",value/1000,value%1000);
}

int leonida_gps_publish(const LeonidaGpsFix *f) {
    static uint64_t next;
    static uint32_t sequence;
    if (!f || f->status>GPS_PAUSED) return 0;
    uint64_t now=milliseconds();
    if (now<next) return 2;
    next=now+100;
    char xyz[96]="null", waypoint[64]="null", mission[64]="null", heading[24]="null", speed[24]="null", wanted[8]="null";
    char x[24], y[24], z[24];
    if (f->status!=GPS_WAITING) {
        if (!coordinate(f->x)||!coordinate(f->y)||!coordinate(f->z)) return 0;
        decimal(x,sizeof x,f->x); decimal(y,sizeof y,f->y); decimal(z,sizeof z,f->z);
        snprintf(xyz,sizeof xyz,"[%s,%s,%s]",x,y,z);
    }
    if ((f->fields&GPS_WAYPOINT) && coordinate(f->waypoint_x) && coordinate(f->waypoint_y)) {
        decimal(x,sizeof x,f->waypoint_x); decimal(y,sizeof y,f->waypoint_y);
        snprintf(waypoint,sizeof waypoint,"[%s,%s]",x,y);
    }
    if (f->status!=GPS_WAITING && (f->fields&GPS_MISSION_WAYPOINT) &&
        coordinate(f->mission_x) && coordinate(f->mission_y)) {
        decimal(x,sizeof x,f->mission_x); decimal(y,sizeof y,f->mission_y);
        snprintf(mission,sizeof mission,"[%s,%s]",x,y);
    }
    if ((f->fields&GPS_HEADING) && f->heading>=0 && f->heading<=360) decimal(heading,sizeof heading,f->heading);
    if ((f->fields&GPS_SPEED) && f->speed>=0 && f->speed<=1000) decimal(speed,sizeof speed,f->speed);
    if ((f->fields&GPS_WANTED) && f->wanted_level<=6) snprintf(wanted,sizeof wanted,"%u",f->wanted_level);
    static const char *states[]={"waiting","tracking","paused"};
    char diagnostics[64]="";
#ifdef LEONIDA_STOCK_READER
    snprintf(diagnostics,sizeof diagnostics,",\"waypointObservation\":%u",f->waypoint_observation);
#endif
    char frame[512];
    int bytes=snprintf(frame,sizeof frame,"{\"v\":1,\"seq\":%u,\"status\":\"%s\",\"xyz\":%s,\"heading\":%s,"
        "\"waypoint\":%s,\"missionWaypoint\":%s,\"vehicleSpeedMps\":%s,\"vehicleSession\":%u,\"wantedLevel\":%s,\"presenterXid\":%u%s}\n",
        ++sequence,states[f->status],xyz,heading,waypoint,mission,speed,f->vehicle_session,wanted,f->presenter_xid,diagnostics);
    return bytes>0 && (size_t)bytes<sizeof frame && handoff(frame,(size_t)bytes);
}
