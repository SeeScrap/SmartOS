"""Every file a document links to - does it exist?

    python tools/check_links.py

Exit code is the number of links that point at nothing, so this can gate a
commit. Written after R8 found six broken links that had been broken since
R1c renamed a header and R5 moved two directories: the paths were updated in
the code, and the documents were not. Nothing noticed, because nothing looked.

Every markdown file in the repository is checked, so a document added later
is covered without this file being touched. Only relative links are checked:
http, mailto and #anchors are somebody else's problem.
"""
import os
import re
import sys

SKIP = {".git", ".pio", "managed_components", "node_modules"}
LINK = re.compile(r"\]\(([^)#:]+?)\)")


def docs():
    """Every markdown file this repository writes itself, in a stable order."""
    found = []
    for root, dirs, files in os.walk("."):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in sorted(files):
            if name.lower().endswith(".md"):
                found.append(os.path.relpath(os.path.join(root, name), "."))
    return found


def main():
    bad = 0
    checked = 0
    for doc in docs():
        base = os.path.dirname(doc)
        text = open(doc, encoding="utf-8").read()
        for m in LINK.finditer(text):
            target = m.group(1)
            if target.startswith(("http", "#", "mailto")):
                continue
            checked += 1
            if not os.path.exists(os.path.normpath(os.path.join(base, target))):
                line = text[: m.start()].count("\n") + 1
                print(f"  {doc}:{line}  -> {target}")
                bad += 1
    print(f"{checked} links checked, {bad} broken")
    return bad


if __name__ == "__main__":
    sys.exit(main())
