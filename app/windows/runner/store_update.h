#ifndef RUNNER_STORE_UPDATE_H_
#define RUNNER_STORE_UPDATE_H_

#include <windows.h>

// Asks the Microsoft Store, through Windows, whether it has a newer version of
// this app. The answer comes to |window| as |message|, always once if this
// returns true: LPARAM is the version (major << 32 | minor << 16 | build), or
// 0 for none, or for an app that isn't from the Store.
bool AskStoreForUpdate(HWND window, UINT message);

#endif  // RUNNER_STORE_UPDATE_H_
