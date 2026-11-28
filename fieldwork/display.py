"""Bounded DISPLAY-HINT presentation; wire encoding is never changed."""
from functools import lru_cache
import codecs
import re
from .i18n import t


@lru_cache(maxsize=128)
def octet_formatter(hint):
    if not hint or len(hint)>1024:
        raise ValueError(t("mib.hint_issue.length"))
    offset=0
    groups=[]
    pattern=re.compile(r"(\*)?([0-9]+)([xdoat])([^0-9*]?)([^0-9*]?)")
    while offset<len(hint):
        match=pattern.match(hint,offset)
        if not match or not 0<=int(match[2])<=65535 or (match[5] and not match[1]):
            raise ValueError(t("mib.hint_issue.group"))
        groups.append((bool(match[1]),int(match[2]),match[3],match[4],match[5]))
        offset=match.end()
    return groups


def octet_text(raw,hint):
    # RFC2579 3.1 presentation, not SNMP/BER encoding. Upstream prettyOut
    # incorrectly repeats the entire hint and places repeat terminators inside
    # a repeated group, so its output cannot be used for these cases.
    groups=octet_formatter(hint)
    offset=index=length=0
    output=[]
    def append(text):
        nonlocal length
        length+=len(text)
        if length>262144:
            raise ValueError(t("mib.hint_issue.output"))
        output.append(text)
    while offset<len(raw):
        start=offset
        repeat,width,form,separator,terminator=groups[index]
        count=raw[offset] if repeat else 1
        if repeat:offset+=1
        for i in range(count):
            if offset>=len(raw):break
            chunk=raw[offset:offset+width]
            offset+=len(chunk)
            if form=="a":text=chunk.decode("ascii")
            elif form=="t":text=codecs.getincrementaldecoder("utf-8")().decode(chunk,final=False)
            else:
                value=int.from_bytes(chunk,"big")
                text=format(value,{"x":"02x","o":"03o","d":"d"}[form])
            append(text)
            if offset<len(raw) and separator and (not terminator or i<count-1):append(separator)
        if terminator and offset<len(raw):append(terminator)
        if offset==start and index==len(groups)-1:
            raise ValueError(t("mib.hint_issue.progress"))
        index=min(index+1,len(groups)-1)
    return "".join(output)


def display_hint(binding,hint,constraints):
    if binding.number is not None:
        if not re.fullmatch(r"[dxob](?:-[0-9]+)?",hint) or ("-" in hint and hint[0]!="d"):
            raise ValueError(t("mib.hint_issue.numeric"))
        number=binding.number
        if hint[0]=="d":
            precision=int(hint.partition("-")[2] or 0)
            if precision>64:
                raise ValueError(t("mib.hint_issue.precision"))
            digits=str(abs(number)).zfill(precision+1)
            return ("-" if number<0 else "")+(digits[:-precision]+"."+digits[-precision:] if precision else digits)
        prefix,base,suffix={"x":("0x","x",""),"o":("0","o",""),"b":("","b","B")}[hint]
        return ("-" if number<0 else "")+prefix+format(abs(number),base)+suffix
    if binding.raw is None:
        raise ValueError(t("mib.hint_issue.type"))
    sizes=constraints.get("size",[])
    if sizes and not any(v["min"]<=len(binding.raw)<=v["max"] for v in sizes):
        raise ValueError(t("mib.hint_issue.size"))
    if len(binding.raw)>65535:
        raise ValueError(t("mib.hint_issue.input"))
    return octet_text(binding.raw,hint)
