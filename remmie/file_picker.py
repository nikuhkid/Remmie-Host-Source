import os
import sys
import tkinter as tk
from tkinter import filedialog


def main():
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        value = filedialog.askopenfilename(parent=root, title="Remmie — choose a file to download")
    finally:
        root.destroy()
    if value:
        sys.stdout.buffer.write(os.fsencode(value))


if __name__ == "__main__":
    main()
