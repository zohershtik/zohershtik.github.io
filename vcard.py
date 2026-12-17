"""קריאת קובץ אנשי קשר (vCard / .vcf) שמייצאים מהטלפון או מגוגל."""
import quopri


def _value(line: str) -> str:
    key, _, val = line.partition(":")
    if "QUOTED-PRINTABLE" in key.upper():
        charset = "utf-8"
        for part in key.split(";"):
            if part.upper().startswith("CHARSET="):
                charset = part.split("=", 1)[1]
        val = quopri.decodestring(val.encode()).decode(charset, errors="ignore")
    return val.replace("\\,", ",").replace("\\;", ";").strip()


def parse_vcf(text: str) -> list[tuple[str, str]]:
    # איחוד שורות מקופלות (שורה שמתחילה ברווח, או המשך של quoted-printable)
    lines, buf = [], ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")):
            buf += raw[1:]
        elif buf.endswith("=") and "QUOTED-PRINTABLE" in buf.upper():
            buf = buf[:-1] + raw
        else:
            if buf:
                lines.append(buf)
            buf = raw
    if buf:
        lines.append(buf)

    result, name, structured, phones = [], "", "", []
    for line in lines:
        key = line.split(":", 1)[0].upper()
        if key.startswith("BEGIN:VCARD") or line.upper() == "BEGIN:VCARD":
            name, structured, phones = "", "", []
        elif key.split(";")[0] == "FN":
            name = _value(line)
        elif key.split(";")[0] == "N":
            parts = _value(line).split(";")
            structured = " ".join(p for p in [parts[1] if len(parts) > 1 else "", parts[0]] if p)
        elif key.split(";")[0] == "TEL" or key.endswith(".TEL") or ".TEL;" in key:
            phone = _value(line)
            if phone:
                phones.append((("CELL" in key) or ("MOBILE" in key), phone))
        elif line.upper() == "END:VCARD":
            final_name = name or structured
            if final_name and phones:
                phones.sort(key=lambda p: not p[0])  # נייד קודם
                result.append((final_name, phones[0][1]))
    return result
