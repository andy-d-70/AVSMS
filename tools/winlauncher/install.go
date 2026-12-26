// Install or update: the program's parts are copied to one fixed folder of the user; the data folder there is never
// touched. No Windows calls here, so that it is tested on any system.
package main

import (
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
)

// what belongs to the program and is replaced as a whole, so that nothing of an older version stays
var parts = []string{"python", "app", "AVSwitch.exe", "README.txt"}

func copyTree(from, to string) error {
	return filepath.WalkDir(from, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rest, err := filepath.Rel(from, path)
		if err != nil {
			return err
		}
		target := filepath.Join(to, rest)
		if d.IsDir() {
			return os.MkdirAll(target, 0o700)
		}
		if !d.Type().IsRegular() {
			return fmt.Errorf("not a plain file: %s", path)
		}
		in, err := os.Open(path)
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o700)
		if err != nil {
			return err
		}
		_, err = io.Copy(out, in)
		return errors.Join(err, out.Close())
	})
}

// install copies the parts of "from" into "to". First everything is copied beside the old parts, then they are
// swapped; if that fails, the old version is put back.
func install(from, to string) error {
	if err := os.MkdirAll(to, 0o700); err != nil {
		return err
	}
	for _, p := range parts {
		os.RemoveAll(filepath.Join(to, p+".new"))
		os.RemoveAll(filepath.Join(to, p+".old"))
		if err := copyTree(filepath.Join(from, p), filepath.Join(to, p+".new")); err != nil {
			return err
		}
	}
	var done []string
	back := func() {
		for _, p := range done {
			os.RemoveAll(filepath.Join(to, p))
			os.Rename(filepath.Join(to, p+".old"), filepath.Join(to, p))
		}
	}
	for _, p := range parts {
		at := filepath.Join(to, p)
		if err := os.Rename(at, at+".old"); err != nil && !errors.Is(err, fs.ErrNotExist) {
			back()
			return err
		}
		done = append(done, p)
		if err := os.Rename(at+".new", at); err != nil {
			back()
			return err
		}
	}
	for _, p := range parts {
		os.RemoveAll(filepath.Join(to, p+".old"))
	}
	return nil
}
