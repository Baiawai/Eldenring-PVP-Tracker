#ifndef TRACKER_NATIVE_PING_RECOVERY_VALIDATION_H
#define TRACKER_NATIVE_PING_RECOVERY_VALIDATION_H
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <evntrace.h>

typedef struct {
    EVENT_TRACE_PROPERTIES props;
    WCHAR name[128];
    WCHAR logfile[1024];
} TraceProperties;

static int expected_session(const TraceProperties *query,const GUID *expected) {
    /* These checks constrain accidental matches; identifiers and properties
       are not proof of origin against another privileged process. */
    return IsEqualGUID(&query->props.Wnode.Guid,expected) && !query->logfile[0] &&
        query->props.LogFileMode==(EVENT_TRACE_SYSTEM_LOGGER_MODE|EVENT_TRACE_REAL_TIME_MODE|EVENT_TRACE_STOP_ON_HYBRID_SHUTDOWN) &&
        query->props.EnableFlags==EVENT_TRACE_FLAG_NETWORK_TCPIP;
}
#endif
