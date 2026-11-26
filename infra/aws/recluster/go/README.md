One file per step. When a file `go/<step>` is on `main`, the runner on the data box (`../runner.sh`) starts
`../<step>.sh` once, with the file's first line as arguments. Deleting a file here does not stop a step.
