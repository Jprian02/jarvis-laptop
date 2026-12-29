// Jarvis.exe: starts Jarvis Laptop with no black window. First run (or setup missing): runs the setup .bat.
#include <windows.h>
#include <wchar.h>

static int exists(const wchar_t *p) { return GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES; }

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR cmd, int show) {
    wchar_t dir[MAX_PATH], py[MAX_PATH], marker[MAX_PATH], agent[MAX_PATH], bat[MAX_PATH], line[MAX_PATH * 2];
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    swprintf(py, MAX_PATH, L"%ls\\.venv\\Scripts\\pythonw.exe", dir);
    swprintf(marker, MAX_PATH, L"%ls\\.venv\\voice_ready5.txt", dir);
    swprintf(agent, MAX_PATH, L"%ls\\agent.py", dir);
    swprintf(bat, MAX_PATH, L"%ls\\start_jarvis_laptop.bat", dir);
    if (!exists(agent)) {
        MessageBoxW(NULL, L"agent.py is missing. Keep Jarvis.exe inside the Laptop Jarvis folder.", L"Jarvis", MB_ICONERROR);
        return 1;
    }
    if (!exists(py) || !exists(marker)) {
        // First run: show the setup window so you can see it install and paste your Gemini key.
        ShellExecuteW(NULL, L"open", bat, NULL, dir, SW_SHOWNORMAL);
        return 0;
    }
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi;
    swprintf(line, MAX_PATH * 2, L"\"%ls\" \"%ls\"", py, agent);
    if (!CreateProcessW(NULL, line, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
        MessageBoxW(NULL, L"Couldn't start Jarvis. Run start_jarvis_laptop.bat to see what's wrong.", L"Jarvis", MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
