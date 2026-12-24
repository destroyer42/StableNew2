"""TEMPORARY: open N files, then run Tk's event loop."""

import sys
import tkinter as tk

held = [open("/dev/null") for _ in range(int(sys.argv[1]))]
root = tk.Tk()
root.withdraw()
print("window up", flush=True)
root.update()
root.after(200, root.quit)
root.mainloop()
print("event loop fine with", len(held), "files open", flush=True)
