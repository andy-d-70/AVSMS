package main

import (
	"os"
	"path/filepath"
	"testing"
)

func put(t *testing.T, root, name, text string) {
	t.Helper()
	path := filepath.Join(root, name)
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}

func read(root, name string) string {
	raw, _ := os.ReadFile(filepath.Join(root, name))
	return string(raw)
}

func release(t *testing.T, version string) string {
	root := t.TempDir()
	put(t, root, "python/python.exe", version)
	put(t, root, "app/switch_overview/web.py", version)
	put(t, root, "AVSwitch.exe", version)
	put(t, root, "README.txt", version)
	return root
}

func TestUpdateReplacesTheProgramAndKeepsTheData(t *testing.T) {
	to := filepath.Join(t.TempDir(), "AVSwitch")
	first := release(t, "one")
	put(t, first, "app/only_in_the_old_version.py", "x")
	if err := install(first, to); err != nil {
		t.Fatal(err)
	}
	put(t, to, "data/data.db", "mine")
	if err := install(release(t, "two"), to); err != nil {
		t.Fatal(err)
	}
	for name, want := range map[string]string{"AVSwitch.exe": "two", "app/switch_overview/web.py": "two", "data/data.db": "mine",
		"app/only_in_the_old_version.py": ""} {
		if got := read(to, name); got != want {
			t.Errorf("%s: %q, want %q", name, got, want)
		}
	}
	if left, _ := filepath.Glob(filepath.Join(to, "*.old")); len(left) > 0 {
		t.Errorf("left over: %v", left)
	}
}

func TestABrokenDownloadLeavesTheInstalledVersion(t *testing.T) {
	to := filepath.Join(t.TempDir(), "AVSwitch")
	if err := install(release(t, "one"), to); err != nil {
		t.Fatal(err)
	}
	broken := release(t, "two")
	os.RemoveAll(filepath.Join(broken, "app"))
	if install(broken, to) == nil {
		t.Fatal("no error")
	}
	if got := read(to, "python/python.exe"); got != "one" {
		t.Errorf("python: %q", got)
	}
}
