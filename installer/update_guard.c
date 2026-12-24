/*
 * winzapp_update_guard.exe — the updater's guardian and its exit notice
 * (client/core/update_guard_launch.py, issue #968).
 *
 * The guardian used to be a PowerShell script in %TEMP%, started with
 * -ExecutionPolicy Bypass by a hidden batch, that compiled C# with Add-Type
 * to create a child suspended and resume it inside a job object; the notice
 * of an update installed on exit was a hidden PowerShell -EncodedCommand.
 * Antivirus engines read both as a trojan at run time (a user uninstalled
 * WinZapp over the alerts). This program does the same work with no script,
 * no compiler and no suspended process:
 *
 *   winzapp_update_guard.exe guard <batch> <lock> <ready> <diagnostic> [<package lease>]
 *     Holds the installer lock (and the update package's lease), creates a
 *     kill-on-close job and starts "cmd.exe /c <batch>" already inside it
 *     (PROC_THREAD_ATTRIBUTE_JOB_LIST), says "ready:<pid>", waits for the
 *     batch and exits with its exit code. Every process the batch started
 *     dies with the job before the locks are released; if this process dies,
 *     closing the job kills them too, so a released lock never leaves an
 *     orphan copy writing the install. Diagnostics are the allowlisted
 *     stages of core/update_guard_diagnostics.py, never a message or path.
 *
 *   winzapp_update_guard.exe notice <file>
 *     Shows the message box of core/update_exit_notice.py. <file> is UTF-8:
 *     "information" or "warning", the title and the text, one per line. The
 *     file is deleted once read.
 *
 * Both command lines are a contract between versions: a WinZapp that lost its
 * own copy runs the one inside the newer package it is installing
 * (update_guard_process.find_guard). Add arguments at the end, optional.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>

#ifndef PROC_THREAD_ATTRIBUTE_JOB_LIST
#define PROC_THREAD_ATTRIBUTE_JOB_LIST 0x0002000D
#endif

#define NOTICE_MAX_BYTES 16384

static const wchar_t *diagnostic_path;

static void report(const char *value)
{
    HANDLE file;
    DWORD written;
    if (!diagnostic_path)
        return;
    file = CreateFileW(diagnostic_path, GENERIC_WRITE, FILE_SHARE_READ, NULL,
                       CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return;  /* best effort, like the script's Write-Diagnostic */
    WriteFile(file, value, (DWORD)strlen(value), &written, NULL);
    CloseHandle(file);
}

static void report_stage(const char *stage)
{
    char text[64];
    snprintf(text, sizeof text, "stage:%s", stage);
    report(text);
}

static void report_error(const char *stage, DWORD code)
{
    char text[64];
    snprintf(text, sizeof text, "error:%s:%lu", stage, (unsigned long)code);
    report(text);
}

static int write_ready(const wchar_t *ready)
{
    wchar_t temporary[MAX_PATH + 8];
    char text[32];
    HANDLE file;
    DWORD written;
    BOOL ok;
    if (swprintf(temporary, MAX_PATH + 8, L"%ls.tmp", ready) < 0)
        return 0;
    snprintf(text, sizeof text, "ready:%lu\n", (unsigned long)GetCurrentProcessId());
    file = CreateFileW(temporary, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return 0;
    ok = WriteFile(file, text, (DWORD)strlen(text), &written, NULL) && FlushFileBuffers(file);
    CloseHandle(file);
    /* Appears whole or not at all; never replaces an earlier answer. */
    return ok && MoveFileExW(temporary, ready, MOVEFILE_WRITE_THROUGH);
}

/* Starts "cmd.exe /d /s /c ""<batch>""" as a member of *job* from its first
 * instruction: nothing the batch starts can run outside it. */
static int start_in_job(const wchar_t *batch, HANDLE job, PROCESS_INFORMATION *process)
{
    wchar_t system[MAX_PATH], cmd[MAX_PATH + 16];
    wchar_t *line;
    size_t size;
    SIZE_T attribute_size = 0;
    STARTUPINFOEXW startup;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes;
    int ok = 0;
    UINT length = GetSystemDirectoryW(system, MAX_PATH);
    if (!length || length >= MAX_PATH)
        return 0;
    if (swprintf(cmd, MAX_PATH + 16, L"%ls\\cmd.exe", system) < 0)
        return 0;
    size = wcslen(cmd) + wcslen(batch) + 32;
    line = (wchar_t *)HeapAlloc(GetProcessHeap(), 0, size * sizeof(wchar_t));
    if (!line)
        return 0;
    swprintf(line, size, L"\"%ls\" /d /s /c \"\"%ls\"\"", cmd, batch);
    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_size);
    attributes = (LPPROC_THREAD_ATTRIBUTE_LIST)HeapAlloc(GetProcessHeap(), 0, attribute_size);
    if (attributes && InitializeProcThreadAttributeList(attributes, 1, 0, &attribute_size)) {
        if (UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                      &job, sizeof job, NULL, NULL)) {
            ZeroMemory(&startup, sizeof startup);
            startup.StartupInfo.cb = sizeof startup;
            startup.lpAttributeList = attributes;
            ok = CreateProcessW(cmd, line, NULL, NULL, FALSE,
                                CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT,
                                NULL, NULL, &startup.StartupInfo, process) != 0;
        }
        DeleteProcThreadAttributeList(attributes);
    }
    {
        DWORD error = GetLastError();
        if (attributes)
            HeapFree(GetProcessHeap(), 0, attributes);
        HeapFree(GetProcessHeap(), 0, line);
        SetLastError(error);
    }
    return ok;
}

/* Kills what is left in the job and waits until it is empty. */
static void empty_job(HANDLE job)
{
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION accounting;
    TerminateJobObject(job, 1);
    while (QueryInformationJobObject(job, JobObjectBasicAccountingInformation, &accounting,
                                     sizeof accounting, NULL)
           && accounting.ActiveProcesses > 0)
        Sleep(25);
}

static int guard(int argc, wchar_t **argv)
{
    const wchar_t *batch, *lock, *ready, *package;
    const char *stage = "guard_lock";
    HANDLE guard_file = INVALID_HANDLE_VALUE, package_file = INVALID_HANDLE_VALUE;
    HANDLE job = NULL;
    PROCESS_INFORMATION process;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limit;
    DWORD result = 1;
    char text[32];

    if (argc < 4 || argc > 5)
        return 2;
    batch = argv[0];
    lock = argv[1];
    ready = argv[2];
    diagnostic_path = argv[3];
    package = argc == 5 ? argv[4] : NULL;
    ZeroMemory(&process, sizeof process);

    report_stage(stage);
    /* Others may read the lock, never take it: core/update_file_lease.py. */
    guard_file = CreateFileW(lock, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, NULL,
                             OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (guard_file == INVALID_HANDLE_VALUE)
        goto failed;
    if (package) {
        stage = "package_lock";
        report_stage(stage);
        package_file = CreateFileW(package, GENERIC_READ, FILE_SHARE_READ, NULL,
                                   OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (package_file == INVALID_HANDLE_VALUE)
            goto failed;
    }
    stage = "job_create";
    report_stage(stage);
    job = CreateJobObjectW(NULL, NULL);
    if (!job)
        goto failed;
    stage = "job_configure";
    report_stage(stage);
    ZeroMemory(&limit, sizeof limit);
    limit.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limit, sizeof limit))
        goto failed;
    stage = "process_create";
    report_stage(stage);
    if (!start_in_job(batch, job, &process))
        goto failed;
    stage = "ready";
    report_stage(stage);
    if (!write_ready(ready))
        goto failed;
    stage = "running";
    report_stage(stage);
    if (WaitForSingleObject(process.hProcess, INFINITE) != WAIT_OBJECT_0)
        goto failed;
    stage = "exit_code";
    if (!GetExitCodeProcess(process.hProcess, &result))
        goto failed;
    snprintf(text, sizeof text, "completed:%lu", (unsigned long)result);
    report(text);
    goto finish;

failed:
    report_error(stage, GetLastError());
    result = 1;
finish:
    if (job) {
        empty_job(job);  /* before the locks: nothing outlives them */
        CloseHandle(job);
    }
    if (process.hThread)
        CloseHandle(process.hThread);
    if (process.hProcess)
        CloseHandle(process.hProcess);
    if (package_file != INVALID_HANDLE_VALUE)
        CloseHandle(package_file);
    if (guard_file != INVALID_HANDLE_VALUE)
        CloseHandle(guard_file);
    return (int)result;
}

/* Splits *text* at its next newline: returns the rest, or NULL. */
static wchar_t *next_line(wchar_t *text)
{
    wchar_t *end = wcschr(text, L'\n');
    if (!end)
        return NULL;
    if (end > text && end[-1] == L'\r')
        end[-1] = 0;
    *end = 0;
    return end + 1;
}

static int notice(const wchar_t *path)
{
    static char bytes[NOTICE_MAX_BYTES + 1];
    static wchar_t text[NOTICE_MAX_BYTES + 1];
    wchar_t *kind, *title, *message;
    DWORD read = 0;
    int length;
    UINT icon;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return 1;
    if (!ReadFile(file, bytes, NOTICE_MAX_BYTES, &read, NULL))
        read = 0;
    CloseHandle(file);
    DeleteFileW(path);
    bytes[read] = 0;
    length = MultiByteToWideChar(CP_UTF8, 0, bytes, (int)read, text, NOTICE_MAX_BYTES);
    if (length <= 0)
        return 1;
    text[length] = 0;
    kind = text;
    if (kind[0] == 0xFEFF)
        kind++;
    title = next_line(kind);
    message = title ? next_line(title) : NULL;
    if (!message)
        return 1;
    icon = wcscmp(kind, L"warning") == 0 ? MB_ICONWARNING : MB_ICONINFORMATION;
    /* DEFAULT_DESKTOP_ONLY brings a box of a background process to the front
     * with the focus, so the screen reader reads it at once. */
    MessageBoxW(NULL, message, title,
                MB_OK | icon | MB_SETFOREGROUND | MB_TOPMOST | MB_DEFAULT_DESKTOP_ONLY);
    return 0;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR command, int show)
{
    int argc = 0, result = 2;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    (void)instance;
    (void)previous;
    (void)command;
    (void)show;
    if (!argv)
        return 2;
    if (argc >= 2 && wcscmp(argv[1], L"guard") == 0)
        result = guard(argc - 2, argv + 2);
    else if (argc == 3 && wcscmp(argv[1], L"notice") == 0)
        result = notice(argv[2]);
    LocalFree(argv);
    return result;
}
