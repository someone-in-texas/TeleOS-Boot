"""Controller navigation on the masked network password keyboard."""
import string


def rows(layer):
    if layer == 2:
        return [string.punctuation[index:index + 8] for index in range(0, 32, 8)]
    keyboard = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]
    return [row.upper() if layer else row for row in keyboard]


def move(sizes, row, col, direction):
    if direction in ("Left", "Right"):
        return row, (col + (1 if direction == "Right" else -1)) % sizes[row]
    target = (row + (1 if direction == "Down" else -1)) % len(sizes)
    return target, int((col + .5) * sizes[target] / sizes[row])


def edit(text, cursor, key):
    if key == "BackSpace" and cursor:
        return text[:cursor - 1] + text[cursor:], cursor - 1
    if key == "Delete":
        return text[:cursor] + text[cursor + 1:], cursor
    if key == "Left":
        return text, max(cursor - 1, 0)
    if key == "Right":
        return text, min(cursor + 1, len(text))
    if len(key) == 1 and key.isprintable() and len(text) < 64:
        return text[:cursor] + key + text[cursor:], cursor + 1
    return text, cursor
