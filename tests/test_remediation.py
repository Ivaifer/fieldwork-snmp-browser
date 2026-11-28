"""Mandatory regressions promoted from the immutable v0.1.0 audit."""
import inspect
from pathlib import Path
from tests import audit_protocol as original

EVIDENCE=Path(__file__).resolve().parents[1]/"docs/verification/v0.1.1/evidence"
EVIDENCE.mkdir(parents=True,exist_ok=True)


def regression(method):
    if inspect.iscoroutinefunction(method):
        async def check(self):
            original.EVIDENCE=EVIDENCE
            await method(self)
    else:
        def check(self):
            original.EVIDENCE=EVIDENCE
            method(self)
    check.__name__=method.__name__
    return check


class CodecRemediation(original.CodecAudit):
    pass


class ProtocolRemediation(original.ProtocolAudit):
    pass


for target,source in ((CodecRemediation,original.CodecAudit),(ProtocolRemediation,original.ProtocolAudit)):
    for name,method in vars(source).items():
        if name.startswith("test_"):
            setattr(target,name,regression(method))
del target,source,name,method


async def error_statuses(self):
    from fieldwork.network import RequestError
    from tests.audit_protocol import BASE
    for status,index in ((1,0),(7,2),(10,2),(17,2)):
        agent=await self.agent(lambda a,m,p,d,s=status,i=index:a.reply(m,p,d,[] if s==1 else None,s,i))
        rows=[]
        with self.assertRaises(RequestError) as error:
            await self.client(agent).execute("SET",[BASE],lambda p,_:rows.extend(p),
                [(BASE+(1,),"INTEGER","1"),(BASE+(2,),"INTEGER","2")])
        self.assertFalse(rows)
        if index:
            self.assertIn(f"VarBind {index}",str(error.exception))
            self.assertIn("1.3.6.1.4.1.49791.100.2",str(error.exception))
        else:
            self.assertIn("error-index=0",str(error.exception))
            self.assertNotIn("VarBind 0",str(error.exception))


ProtocolRemediation.test_error_status_index_and_too_big=error_statuses
