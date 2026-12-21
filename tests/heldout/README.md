# Held-out cases

Other models wrote these eight sets of tries on cases whittle's builders never saw. Each case's `expected.txt` was
written before the case first ran: what the right answer is, and which answers count as wrong. The main README's
held-out numbers come from these cases.

Each case folder holds the input files, `cmd.txt` (the command as it first ran; a first line `WSL` means it ran on
Linux, under WSL Ubuntu) and `expected.txt`. `grades.tsv` gives every case's grade on the build named in its row:

- **RIGHT**: whittle's answer is one `expected.txt` accepts, or whittle stopped and said plainly why it could not
  verify, where `expected.txt` counts that as right.
- **REFUSED**: whittle saved no answer it called verified, and `expected.txt` wanted one.
- **WRONG-VERIFIED**: whittle printed `verified` on an answer `expected.txt` rules out.

To re-run them with this checkout:

    python3 tests/heldout/rerun.py            # every case this machine can run (a few minutes to an hour)
    python3 tests/heldout/rerun.py set6 H0    # only cases whose set/name contains each word

It runs each case in a temporary copy, skips cases graded on the other OS family or needing a tool you lack
(gcc, cargo, dotnet, node, ghc, ...), and prints whittle's last lines and saved answer beside the recorded grade.
The grade itself is a reading of that answer against `expected.txt`.

Left out of this folder: six cases whose files hold the machine paths of the computer they ran on (F20, G17, H22,
I32 and I33 compare two environment dumps; J13's archive names its user), and J10, which holds a
git repository that git cannot store inside this one. All seven are listed in `grades.tsv` with their grades. The
compiled test programs are left out too: each case's `build.sh` rebuilds them. File modes and links, which git
does not keep, are put back by a case's `setup.sh`; `rerun.py` runs both. Build output and the runs' own logs
are left out as well. F26's `build.sh` was added here, with the line its set's report gives.

These files are inputs for whittle, not part of its test suite: `python3 -m unittest discover -s tests` does not
enter this folder, and pytest is told to skip it (`conftest.py`).
