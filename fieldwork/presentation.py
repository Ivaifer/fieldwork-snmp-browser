"""Localized labels around original packet metadata and unchanged protocol messages."""
from .i18n import header,t

KEYS={
    "timestamp":"Timestamp","direction":"Direction","source":"Source","destination":"Destination",
    "version":"Version","pdu":"PDU","request_id":"Request ID","message_id":"Message ID","bytes":"Bytes",
    "username":"Username","level":"Security level","engine_id":"Engine ID","boots":"Boots","engine_time":"Engine time",
    "rtt_ms":"RTT","retry":"Retry","kind":"Type","notification":"Trap OID","enterprise":"Enterprise OID",
}
LABELS={
    "error_status":"info.error_status","error_index":"info.error_index","generic":"info.generic",
    "specific":"info.specific","agent":"label.agent","uptime":"label.uptime","context":"label.context",
    "acknowledged":"info.ack","non_repeaters":"label.non","max_repetitions":"label.rep",
    "issue":"info.issue","report":"info.report","discovery":"info.discovery","channel":"info.channel",
}
HINTS={"Unknown Engine ID":"usm.engine","Unknown User Name":"usm.user","Not In Time Window":"usm.time",
       "Wrong Digest":"usm.digest","Decryption Error":"usm.decrypt","Unsupported Security Level":"usm.level"}


def detail_lines(record):
    lines=[]
    for k,value in record.items():
        if k in KEYS:
            caption=header(KEYS[k])
        elif k in LABELS:
            caption=t(LABELS[k])
        else:
            continue
        if k in ("source","destination"):
            host,port=value
            value=f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        elif k=="acknowledged":
            if value is None:
                continue
            value=t("status.ack" if value else "status.ack_failed")
        elif k=="channel":
            value=t({"Request":"tab.requests","Sender":"label.sender","Receiver":"label.receiver",
                     "Polling":"poll.title","Comparison":"diff.trace"}[value])
        lines.append(f"{caption}   {value}")
        if k in ("report","issue") and value in HINTS:
            lines.append(str(t(HINTS[value])))
    return lines


def packet_text(frame):
    lines=detail_lines(frame)
    if bindings:=frame.get("varbinds"):
        lines+=["","VarBind",*[f"{name}   {kind}   {value}" for name,kind,value in bindings]]
    if "_raw" in frame:
        data=frame["_raw"]
        lines+=["",str(t("notice.raw_bytes")),*[f"{i:04X}   "+data[i:i+16].hex(" ").upper() for i in range(0,len(data),16)]]
    return "\n".join(lines)

