"""BROWSER handler for hidden provider CLI login: emit its link, never open UI."""
import sys

if __name__ == "__main__":
    for value in sys.argv[1:]:
        if value.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
            print(value, flush=True)
