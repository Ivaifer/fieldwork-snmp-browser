"""Preserve conformance data already parsed by PySMI's pinned Lark grammar.

No separate SMI grammar or regex parser: extend only the upstream AST builder's
otherwise lossy metadata transformations. Legacy AST stays compatible with PySMI.
"""
from pysmi.parser.lark_parser import _BootstrapAstBuilder


class RichName(str):
    def __new__(cls,value,details=None):
        item=super().__new__(cls,value)
        item.details=details or {}
        return item


class RichModule(tuple):
    def __new__(cls,value,details=None):
        item=super().__new__(cls,value)
        item.details=details or {}
        return item


def symbol(value):
    if isinstance(value,(tuple,list)) and value and value[0]=="objectIdentifier":
        return ".".join(str(v[0] if isinstance(v,tuple) else v) for v in value[1])
    return str(value)


class MetadataBuilder(_BootstrapAstBuilder):
    def __init__(self,options):
        super().__init__(options)
        self.details={}

    def compliance_group(self,items):
        return RichName(symbol(items[0]),{"kind":"GROUP","object":symbol(items[0]),"description":items[1]})

    def compliance_object(self,items):
        return RichName(symbol(items[0]),self.refinement(items,"OBJECT"))

    @staticmethod
    def refinement(items,kind):
        result={"kind":kind,"object":symbol(items[0]),"description":items[-1]}
        for value in items[1:-1]:
            if not isinstance(value,tuple) or not value:
                continue
            key={"WriteSyntax":"WRITE-SYNTAX","MIN-ACCESS":"MIN-ACCESS","ACCESS":"ACCESS",
                 "CREATION-REQUIRES":"CREATION-REQUIRES","DEFVAL":"DEFVAL"}.get(value[0],"SYNTAX")
            result[key]=value[1] if key!="SYNTAX" else value
        return result

    def compliance_module(self,items):
        legacy=super().compliance_module(items)
        details={"module":items[0],"mandatory_groups":[],"refinements":[]}
        for item in items[1:]:
            if isinstance(item,tuple) and item[0]=="MandatoryGroups":
                details["mandatory_groups"]=[str(v) for v in item[1]]
            elif isinstance(item,tuple) and item[0]=="Compliances":
                details["refinements"]=[v.details for v in item[1] if isinstance(v,RichName)]
        return RichModule(legacy,details)

    def module_compliance_clause(self,items):
        legacy=super().module_compliance_clause(items)
        self.details[str(items[0])]={"compliance":[v.details for v in legacy[5][1]]}
        return legacy

    def module_name_capabilities(self,items):
        return {"module":str(items[0]),"module_oid":symbol(items[1]) if len(items)>1 and items[1] else ""}

    def capabilities_group(self,items):return symbol(items[0])
    def capabilities_groups(self,items):return list(items)
    def variation(self,items):return self.refinement(items,"VARIATION")
    def variations(self,items):return list(items)
    def variation_part(self,items):return items[0] if items and items[0] else []
    def variation_access(self,items):return str(items[0])
    def variation_access_part(self,items):return ("ACCESS",items[0])
    def cell(self,items):return symbol(items[0])
    def cells(self,items):return list(items)
    def creation_part(self,items):return ("CREATION-REQUIRES",items[0])
    def creation_no_cells(self,items):return ("CREATION-REQUIRES",[])

    def module_capabilities(self,items):
        return {**items[0],"includes":items[1],"variations":items[2] or []}

    def modules_capabilities(self,items):return list(items)
    def module_part_capabilities(self,items):return items[0] if items and items[0] else []

    def agent_capabilities_clause(self,items):
        legacy=super().agent_capabilities_clause(items)
        supports=next((v for v in items[4:-1] if isinstance(v,list)),[])
        self.details[str(items[0])]={"supports":supports}
        return legacy
