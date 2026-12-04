import re
from difflib import SequenceMatcher
from os.path import commonprefix


def comparable(text):
    return re.sub(r"\s+", "", text)


def paragraphs(text):
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def inline_edits(before, after):
    prefix = len(commonprefix([before, after]))
    left, right = before[prefix:], after[prefix:]
    suffix = len(commonprefix([left[::-1], right[::-1]]))
    if suffix:
        left, right = left[:-suffix], right[:-suffix]
    # Bound the quadratic fine-grained pass for large rewrites.
    if len(left) * len(right) > 1_000_000:
        return [dict(start=prefix, end=len(before) - suffix,
                     after_start=prefix, after_end=len(after) - suffix)]
    return [
        dict(start=prefix + a, end=prefix + b, after_start=prefix + c, after_end=prefix + d)
        for tag, a, b, c, d in SequenceMatcher(None, left, right, autojunk=False).get_opcodes()
        if tag != "equal"
    ]


def analysis_change(block):
    change = {key: value for key, value in block.items() if key != "inline"}
    if not block["inline"]:
        return change

    # Keep every changed character and up to 80 neighboring characters on either side.
    windows = []
    before, after = change.pop("before"), change.pop("after")
    for edit in block["inline"]:
        a, b = max(0, edit["start"] - 80), min(len(before), edit["end"] + 80)
        c, d = max(0, edit["after_start"] - 80), min(len(after), edit["after_end"] + 80)
        if windows and (a <= windows[-1][1] or c <= windows[-1][3]):
            start, _, after_start, _ = windows[-1]
            windows[-1] = (start, b, after_start, d)
        else:
            windows.append((a, b, c, d))
    change["fragments"] = [
        dict(before=before[a:b], after=after[c:d]) for a, b, c, d in windows
    ]
    return change


def compare(before, after, turn_id):
    if comparable(before) == comparable(after):
        return [{"change_type": "equal", "after": after}] if after else []

    old, new = paragraphs(before), paragraphs(after)
    matcher = SequenceMatcher(None, list(map(comparable, old)), list(map(comparable, new)))
    # Group changed paragraphs separated by up to one unchanged paragraph.
    changes = [
        (group[0][1], group[-1][2], group[0][3], group[-1][4])
        for group in matcher.get_grouped_opcodes(n=0)
    ]
    merged = []
    for a, b, c, d in changes:
        if merged and a - merged[-1][1] <= 1:
            merged[-1] = (merged[-1][0], b, merged[-1][2], d)
        else:
            merged.append((a, b, c, d))
    blocks = []
    cursor = 0
    for index, (a, b, c, d) in enumerate(merged, 1):
        if c > cursor:
            blocks.append(dict(change_type="equal", after="\n".join(new[cursor:c])))
        left, right = "\n".join(old[a:b]), "\n".join(new[c:d])
        blocks.append(dict(
            diff_id=f"{turn_id}:{index}",
            change_type="replace" if left and right else "delete" if left else "insert",
            before=left, after=right,
            context_before=new[c - 1][-120:] if c else "",
            context_after=new[d][:120] if d < len(new) else "",
            inline=inline_edits(left, right) if left and right else [],
        ))
        cursor = d
    if cursor < len(new):
        blocks.append(dict(change_type="equal", after="\n".join(new[cursor:])))
    return blocks
