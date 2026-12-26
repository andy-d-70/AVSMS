//go:build windows

// AVSwitch.exe: the icon next to the clock that starts, stops and restarts the portable app. It only runs the bundled
// Python (python\) with switch_overview.winapp; everything the app does is in there. Standard library only.
package main

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

const (
	title = "AV Switch Management System"

	wmDestroy, wmCommand, wmEndSession  = 0x0002, 0x0111, 0x0016
	wmLButtonUp, wmRButtonUp, wmTray    = 0x0202, 0x0205, 0x8001
	nimAdd, nimModify, nimDelete        = 0, 1, 2
	mfString, mfGrayed, mfSeparator     = 0x0000, 0x0001, 0x0800
	idOpen, idToggle, idRestart, idQuit = 1, 2, 3, 4
	idYes, idNo                         = 6, 7
	createNewConsole, createNoWindow    = 0x00000010, 0x08000000
)

type notifyIcon struct {
	size             uint32
	wnd              uintptr
	id, flags, msg   uint32
	icon             uintptr
	tip              [128]uint16
	state, stateMask uint32
	info             [256]uint16
	version          uint32
	infoTitle        [64]uint16
	infoFlags        uint32
	guid             [16]byte
	balloonIcon      uintptr
}

var _ [976]byte = [unsafe.Sizeof(notifyIcon{})]byte{} // NOTIFYICONDATAW on 64-bit Windows

type wndClass struct {
	size, style                        uint32
	proc                               uintptr
	clsExtra, wndExtra                 int32
	instance, icon, cursor, background uintptr
	menuName, className                *uint16
	iconSm                             uintptr
}

type message struct {
	wnd            uintptr
	message        uint32
	wParam, lParam uintptr
	time           uint32
	x, y           int32
	private        uint32
}

var (
	user32   = syscall.NewLazyDLL("user32.dll")
	shell32  = syscall.NewLazyDLL("shell32.dll")
	kernel32 = syscall.NewLazyDLL("kernel32.dll")

	registerClass = user32.NewProc("RegisterClassExW")
	createWindow  = user32.NewProc("CreateWindowExW")
	defWindowProc = user32.NewProc("DefWindowProcW")
	getMessage    = user32.NewProc("GetMessageW")
	dispatch      = user32.NewProc("DispatchMessageW")
	postQuit      = user32.NewProc("PostQuitMessage")
	createMenu    = user32.NewProc("CreatePopupMenu")
	appendMenu    = user32.NewProc("AppendMenuW")
	trackMenu     = user32.NewProc("TrackPopupMenu")
	destroyMenu   = user32.NewProc("DestroyMenu")
	cursorPos     = user32.NewProc("GetCursorPos")
	setForeground = user32.NewProc("SetForegroundWindow")
	loadIcon      = user32.NewProc("LoadIconW")
	windowMessage = user32.NewProc("RegisterWindowMessageW")
	messageBox    = user32.NewProc("MessageBoxW")
	shellNotify   = shell32.NewProc("Shell_NotifyIconW")
	shellExecute  = shell32.NewProc("ShellExecuteW")
	createMutex   = kernel32.NewProc("CreateMutexW")
	findWindow    = user32.NewProc("FindWindowW")
	postMessage   = user32.NewProc("PostMessageW")
	moduleHandle  = kernel32.NewProc("GetModuleHandleW")

	home            string
	icon            notifyIcon
	taskbarRestarts uintptr

	lock    sync.Mutex // one start or stop at a time
	stateMu sync.Mutex
	server  *exec.Cmd
	done    chan struct{}
)

func text(s string) *uint16 { p, _ := syscall.UTF16PtrFromString(s); return p }
func ptr(s string) uintptr  { return uintptr(unsafe.Pointer(text(s))) }

func url() string {
	port := "8443"
	if raw, err := os.ReadFile(filepath.Join(home, "data", "config.yaml")); err == nil {
		if m := regexp.MustCompile(`(?m)^\s+port:\s*(\d+)\s*$`).FindSubmatch(raw); m != nil {
			port = string(m[1])
		}
	}
	return "http://127.0.0.1:" + port + "/"
}

func open() { shellExecute.Call(0, ptr("open"), ptr(url()), 0, 0, 1) }

func fail(s string) { messageBox.Call(0, ptr(s), ptr(title), 0x10) }

// offerInstall asks, at the first start of a folder that has no data yet, whether to install or update in the user's
// fixed folder. true: nothing more to do here (the installed program was started, or the user cancelled).
func offerInstall() bool {
	local := os.Getenv("LOCALAPPDATA")
	if local == "" {
		return false
	}
	target := filepath.Join(local, "AVSwitch")
	if strings.EqualFold(filepath.Clean(home), target) {
		return false
	}
	if _, err := os.Stat(filepath.Join(home, "data")); err == nil {
		return false // already used from this folder
	}
	verb := "Install"
	if _, err := os.Stat(filepath.Join(target, "app")); err == nil {
		verb = "Update the installation"
	}
	question := verb + " in\n" + target + " ?\n\nYes: " + strings.ToLower(verb[:1]) + verb[1:] + " there and start it. Settings and data there are kept." +
		"\nNo: run from this folder, without installing."
	switch answer, _, _ := messageBox.Call(0, ptr(question), ptr(title), 0x10023); answer { // yes, no, cancel; question mark; in front
	case idNo:
		return false
	case idYes:
	default:
		return true
	}
	quitRunning()
	if _, err := os.Stat(filepath.Join(target, "python", "python.exe")); err == nil {
		old := home
		home = target
		python("python.exe", createNoWindow, "--stop").Run() // a server whose icon is gone
		home = old
	}
	var err error
	for try := 0; try < 10; try++ { // Windows lets go of the files a moment after a program ends
		if err = install(home, target); err == nil {
			break
		}
		time.Sleep(time.Second)
	}
	if err != nil {
		fail("Not installed, nothing was changed:\n" + err.Error() + "\n\nClose the running app and try again.")
		return true
	}
	shortcut(filepath.Join(target, "AVSwitch.exe"))
	if err := exec.Command(filepath.Join(target, "AVSwitch.exe")).Start(); err != nil {
		fail("Installed, but not started:\n" + err.Error())
	}
	return true
}

// quitRunning asks a running icon to stop its app and leave, and waits for it.
func quitRunning() {
	for try := 0; try < 60; try++ {
		wnd, _, _ := findWindow.Call(ptr("AVSwitchLauncher"), 0)
		if wnd == 0 {
			return
		}
		if try%20 == 0 {
			postMessage.Call(wnd, wmCommand, idQuit, 0)
		}
		time.Sleep(500 * time.Millisecond)
	}
}

// shortcut puts the installed program into the start menu; the paths go in by the environment, never into the command.
func shortcut(exe string) {
	limit, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(limit, filepath.Join(os.Getenv("SystemRoot"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
		"-NoProfile", "-NonInteractive", "-Command",
		"$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'AV Switch.lnk'));"+
			"$s.TargetPath=$env:AVSWITCH_EXE;$s.WorkingDirectory=Split-Path $env:AVSWITCH_EXE;$s.Save()")
	cmd.Env = append(os.Environ(), "AVSWITCH_EXE="+exe)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWindow}
	cmd.Run() // a missing shortcut is no reason to stop
}

// python runs the bundled interpreter on the app; flags decides about a console window.
func python(exe string, flags uint32, args ...string) *exec.Cmd {
	cmd := exec.Command(filepath.Join(home, "python", exe), append([]string{"-X", "utf8", "-m", "switch_overview.winapp"}, args...)...)
	cmd.Dir = home
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: flags}
	return cmd
}

func running() bool { stateMu.Lock(); defer stateMu.Unlock(); return server != nil }

func show(action uintptr) {
	state := "stopped"
	if running() {
		state = "running"
	}
	stateMu.Lock()
	defer stateMu.Unlock()
	icon.tip = [128]uint16{}
	tip, _ := syscall.UTF16FromString(title + " - " + state)
	copy(icon.tip[:127], tip)
	shellNotify.Call(action, uintptr(unsafe.Pointer(&icon)))
}

// start and stop are called with lock held.
func start(browser bool) {
	if running() {
		return
	}
	python("python.exe", createNoWindow, "--stop").Run() // one left over from before
	args := []string{}
	if !browser {
		args = append(args, "--no-browser")
	}
	cmd := python("pythonw.exe", 0, args...)
	if err := cmd.Start(); err != nil {
		fail("The app could not be started:\n" + err.Error())
		return
	}
	finished := make(chan struct{})
	stateMu.Lock()
	server, done = cmd, finished
	stateMu.Unlock()
	go func() {
		cmd.Wait() // a failed start says why by itself (winapp.tell)
		stateMu.Lock()
		if server == cmd {
			server = nil
		}
		stateMu.Unlock()
		close(finished)
		show(nimModify)
	}()
	show(nimModify)
}

func stop() {
	stateMu.Lock()
	cmd, finished := server, done
	stateMu.Unlock()
	if cmd == nil {
		return
	}
	python("python.exe", createNoWindow, "--stop").Run()
	select {
	case <-finished:
	case <-time.After(5 * time.Second):
		cmd.Process.Kill()
		<-finished
	}
}

// act runs away from the window's thread, so the icon keeps answering.
func act(f func()) {
	go func() {
		lock.Lock()
		defer lock.Unlock()
		f()
	}()
}

func menu(wnd uintptr) {
	m, _, _ := createMenu.Call()
	up := running()
	toggle, restart := "Start", uintptr(mfGrayed)
	if up {
		toggle, restart = "Stop", mfString
	}
	openFlags := uintptr(mfGrayed)
	if up {
		openFlags = mfString
	}
	appendMenu.Call(m, openFlags, idOpen, ptr("Open"))
	appendMenu.Call(m, mfString, idToggle, ptr(toggle))
	appendMenu.Call(m, restart, idRestart, ptr("Restart"))
	appendMenu.Call(m, mfSeparator, 0, 0)
	appendMenu.Call(m, mfString, idQuit, ptr("Quit"))
	var at struct{ x, y int32 }
	cursorPos.Call(uintptr(unsafe.Pointer(&at)))
	setForeground.Call(wnd) // else the menu does not close on a click elsewhere
	trackMenu.Call(m, 0, uintptr(at.x), uintptr(at.y), 0, wnd, 0)
	destroyMenu.Call(m)
}

func proc(wnd, msg, wParam, lParam uintptr) uintptr {
	switch {
	case msg == wmTray && lParam == wmLButtonUp:
		if running() {
			open()
		} else {
			act(func() { start(true) })
		}
	case msg == wmTray && lParam == wmRButtonUp:
		menu(wnd)
	case msg == wmCommand:
		switch wParam & 0xffff {
		case idOpen:
			open()
		case idToggle:
			if running() {
				act(stop)
			} else {
				act(func() { start(false) })
			}
		case idRestart:
			act(func() { stop(); start(false) })
		case idQuit:
			act(func() {
				stop()
				shellNotify.Call(nimDelete, uintptr(unsafe.Pointer(&icon)))
				os.Exit(0)
			})
		}
	case msg == wmEndSession && wParam != 0: // signing out or shutting down
		lock.Lock()
		stop()
		lock.Unlock()
	case msg == wmDestroy:
		postQuit.Call(0)
	case taskbarRestarts != 0 && msg == taskbarRestarts: // the Explorer restarted and forgot the icons
		show(nimAdd)
	default:
		r, _, _ := defWindowProc.Call(wnd, msg, wParam, lParam)
		return r
	}
	return 0
}

func main() {
	runtime.LockOSThread()
	self, err := os.Executable()
	if err != nil {
		fail(err.Error())
		return
	}
	home = filepath.Dir(self)
	if offerInstall() {
		return
	}
	// a second start (the icon pinned to the taskbar) only shows the app
	_, _, busy := createMutex.Call(0, 0, ptr(`Local\AVSwitchLauncher`))
	if busy == syscall.ERROR_ALREADY_EXISTS {
		open()
		return
	}
	password := filepath.Join(home, "data", "htpasswd")
	if _, err := os.Stat(password); err != nil {
		python("python.exe", createNewConsole, "--setup").Run() // the only window: the first password
		if _, err := os.Stat(password); err != nil {
			return
		}
	}

	instance, _, _ := moduleHandle.Call(0)
	picture, _, _ := loadIcon.Call(instance, 1)
	class := wndClass{proc: syscall.NewCallback(proc), instance: instance, className: text("AVSwitchLauncher"), icon: picture}
	class.size = uint32(unsafe.Sizeof(class))
	registerClass.Call(uintptr(unsafe.Pointer(&class)))
	taskbarRestarts, _, _ = windowMessage.Call(ptr("TaskbarCreated"))
	// a hidden top-level window: it gets the taskbar and sign-out messages
	wnd, _, _ := createWindow.Call(0, ptr("AVSwitchLauncher"), ptr(title), 0, 0, 0, 0, 0, 0, 0, instance, 0)
	if wnd == 0 {
		fail("The launcher could not create its window.")
		return
	}
	icon = notifyIcon{wnd: wnd, id: 1, flags: 1 | 2 | 4, msg: wmTray, icon: picture} // message, icon, tip
	icon.size = uint32(unsafe.Sizeof(icon))
	show(nimAdd)
	act(func() { start(true) })

	var m message
	for {
		r, _, _ := getMessage.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) <= 0 {
			return
		}
		dispatch.Call(uintptr(unsafe.Pointer(&m)))
	}
}
