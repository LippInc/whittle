"""Starting and ending a run's whole process tree, which differs per system: on Windows a Job Object per run,
on Linux and macOS a process group per run, and on Linux whittle as the subreaper of what leaves its group."""
import contextlib
import os
import signal
import subprocess
import sys
import time


if os.name == 'nt':
    NEW_GROUP = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    NEW_GROUP = {'start_new_session': True}


RUN_MARK = 'WHITTLE_RUN'  # an environment variable each run gets (a uuid, masked in any message): what a run left
#                           behind carries it, so whittle knows whose it is (Linux, see Runner.reap)


def windows_jobs():
    """Windows: a run starts suspended, goes into a Job Object of its own, and only then runs, so all it starts is in
    the job too, and ending the job ends it all at once: a `cmd /c start /b` child outlived its run before (taskkill /T
    found no tree once its parent had ended), and a folder it held stayed. The job is closed with whittle too
    (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE), so a whittle that is killed takes its runs with it. None where Windows has
    no jobs to give: runs then start without one."""
    import ctypes
    from ctypes import wintypes
    k32, ntdll = ctypes.WinDLL('kernel32', use_last_error=True), ctypes.WinDLL('ntdll')
    for name, args in (('CreateJobObjectW', [ctypes.c_void_p, wintypes.LPCWSTR]),
                       ('SetInformationJobObject', [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]),
                       ('AssignProcessToJobObject', [wintypes.HANDLE, wintypes.HANDLE]),
                       ('TerminateJobObject', [wintypes.HANDLE, wintypes.UINT]),
                       ('QueryInformationJobObject', [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                      ctypes.c_void_p]),
                       ('CloseHandle', [wintypes.HANDLE]), ('GetCurrentProcess', [])):
        getattr(k32, name).argtypes = args
    k32.CreateJobObjectW.restype = k32.GetCurrentProcess.restype = wintypes.HANDLE
    ntdll.NtResumeProcess.argtypes, ntdll.NtResumeProcess.restype = [wintypes.HANDLE], ctypes.c_long
    create_suspended, kill_on_job_close = 0x4, 0x2000  # the Windows API's flags and information classes by number
    extended_limits, basic_accounting, exit_code = 9, 1, 1

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [('times', ctypes.c_int64 * 2), ('LimitFlags', wintypes.DWORD),
                    ('working_set', ctypes.c_size_t * 2), ('ActiveProcessLimit', wintypes.DWORD),
                    ('Affinity', ctypes.c_size_t), ('classes', wintypes.DWORD * 2), ('io', ctypes.c_uint64 * 6),
                    ('memory', ctypes.c_size_t * 4)]

    class Counts(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [('times', ctypes.c_int64 * 4), ('faults', wintypes.DWORD), ('TotalProcesses', wintypes.DWORD),
                    ('ActiveProcesses', wintypes.DWORD), ('terminated', wintypes.DWORD)]

    def closing_job():
        """A new job that ends all of its processes when its last handle closes; None if Windows refused it."""
        job = k32.CreateJobObjectW(None, None)
        limits = Limits(LimitFlags=kill_on_job_close)
        if job and k32.SetInformationJobObject(job, extended_limits, ctypes.byref(limits), ctypes.sizeof(limits)):
            return job
        if job:
            k32.CloseHandle(job)
        return None

    class Jobs:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | create_suspended
        home_job = None

        @staticmethod
        def home():
            """Put whittle itself into a job closed with it, before its first run (whittle run as a program only: a
            process that imports whittle may mean its children to outlive it). A run gets its own job only a moment
            after it starts suspended (see adopt), and a whittle killed in that moment left the run suspended for good,
            holding its work folder: 10 stayed from one night of kill tests. What whittle starts is in this job from
            its first instant (a child is in its parent's job), so it ends with whittle. Once; None if refused."""
            if Jobs.home_job is None:
                job = closing_job()
                if job and not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
                    k32.CloseHandle(job)
                    job = None
                Jobs.home_job = job or False  # never closed: whittle's end closes it
            return Jobs.home_job or None

        @staticmethod
        def adopt(proc):
            """Put a run started suspended into a new job, then let it run; the job, or None if Windows refused it.
            Popen keeps the process's handle only in `_handle`, and no public call gives it."""
            job = closing_job()
            if job and not k32.AssignProcessToJobObject(job, int(proc._handle)):
                k32.CloseHandle(job)
                job = None
            if ntdll.NtResumeProcess(int(proc._handle)):
                if job:
                    k32.TerminateJobObject(job, exit_code)
                    k32.CloseHandle(job)
                proc.kill()
                raise OSError(f'Windows did not let {proc.args[0]} start')
            return job or None

        @staticmethod
        def end(job):
            """End every process of a job, wait (up to 5 s) until they have exited and let go of their files."""
            k32.TerminateJobObject(job, exit_code)
            counts = Counts()
            for _ in range(500):
                read = k32.QueryInformationJobObject(job, basic_accounting, ctypes.byref(counts),
                                                     ctypes.sizeof(counts), None)
                if not read or not counts.ActiveProcesses:
                    break
                time.sleep(0.01)
            k32.CloseHandle(job)

    job = k32.CreateJobObjectW(None, None)  # can this process make jobs at all?
    if not job:
        return None
    k32.CloseHandle(job)
    return Jobs


JOBS = None  # on Windows, the Jobs that start and end each run (see windows_jobs); None elsewhere, or if refused
if os.name == 'nt':
    with contextlib.suppress(OSError, AttributeError):
        JOBS = windows_jobs()


def kill_tree(proc):
    """Kill a run and everything it started; killing only the parent would leave e.g. `pytest -n 4` workers alive. On
    Windows a run in a Job Object (see windows_jobs) ends with its job, else taskkill ends its tree; on Linux and macOS
    its process group goes, and on Linux what left the group comes back to whittle (see Runner.reap)."""
    job = proc.__dict__.pop('job', None)  # taken once: stop_all() and the run's own thread may both end it
    if job is not None:
        JOBS.end(job)
    elif os.name == 'nt':
        try:
            done = subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            done = None
        if done is None or done.returncode:
            with contextlib.suppress(OSError):
                proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            with contextlib.suppress(OSError):
                proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(5)


def subreaper():
    """Linux: make whittle the child subreaper of all it starts (prctl PR_SET_CHILD_SUBREAPER), so a process a run
    left outside its process group (`setsid x &`, a daemon's double fork) comes back to whittle as its child when its
    parent ends, instead of to init, where nothing could find it: 26 of 26 such processes outlived the search. False
    where that cannot be done (macOS has no subreaper: see the README's Limits)."""
    if not sys.platform.startswith('linux'):
        return False
    try:
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


def children():
    """The pids of this process's children (Linux: /proc, of each of its threads)."""
    pids = set()
    with contextlib.suppress(OSError):
        for task in os.listdir('/proc/self/task'):
            with contextlib.suppress(OSError), open(f'/proc/self/task/{task}/children') as f:
                pids.update(int(pid) for pid in f.read().split())
    return pids


def mark_of(pid):
    """The RUN_MARK a process was started with, b'' if none; None if it has exited (a zombie, to be reaped)."""
    try:
        with open(f'/proc/{pid}/stat', 'rb') as f:
            if f.read().rpartition(b')')[2].split()[:1] == [b'Z']:
                return None
        with open(f'/proc/{pid}/environ', 'rb') as f:
            environ = f.read()
    except OSError:
        return None
    prefix = RUN_MARK.encode() + b'='
    return next((entry[len(prefix):] for entry in environ.split(b'\0') if entry.startswith(prefix)), b'')
