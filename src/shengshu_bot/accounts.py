from __future__ import annotations

import base64, ctypes, hashlib, hmac, json, os, re, uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import yaml

_ID=re.compile(r"^[a-z0-9][a-z0-9-]*$");_FIELD=re.compile(r"^[a-z][a-z0-9_]*$")
_TYPES={"string":str,"integer":int,"float":(int,float),"boolean":bool}
LEGACY_ALIASES={"username":"login_name","password":"login_password","uuid":"account_uuid","server":"server"}
LEGACY_DEFINITIONS={
 "login_name":{"label":"登录账号","type":"string","secret":False,"unique":False},
 "login_password":{"label":"登录密码","type":"string","secret":True,"unique":False},
 "account_uuid":{"label":"UUID","type":"string","secret":False,"unique":True},
 "server":{"label":"所选区服","type":"string","secret":False,"unique":False}}

def _blob(data:bytes,protect:bool)->bytes:
 if os.name!="nt":raise RuntimeError("账号凭据加密仅支持 Windows DPAPI")
 class BLOB(ctypes.Structure):_fields_=[("cbData",ctypes.c_uint32),("pbData",ctypes.POINTER(ctypes.c_ubyte))]
 raw=(ctypes.c_ubyte*len(data)).from_buffer_copy(data);src=BLOB(len(data),raw);out=BLOB()
 crypt=ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
 crypt.argtypes=[ctypes.POINTER(BLOB),ctypes.c_wchar_p,ctypes.POINTER(BLOB),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_uint32,ctypes.POINTER(BLOB)];crypt.restype=ctypes.c_bool
 if not crypt(ctypes.byref(src),None,None,None,None,1,ctypes.byref(out)):raise RuntimeError("账号凭据加密/解密失败")
 try:return ctypes.string_at(out.pbData,out.cbData)
 finally:ctypes.windll.kernel32.LocalFree(out.pbData)

def encrypt_password(value:str)->str:
 data=value.encode()
 try:return "dpapi:"+base64.b64encode(_blob(data,True)).decode("ascii")
 except RuntimeError:
  key=os.environ.get("SHENGSHU_ACCOUNT_KEY")
  if not key:raise RuntimeError("DPAPI 不可用；请设置 SHENGSHU_ACCOUNT_KEY")
  nonce=os.urandom(16);stream=b"";counter=0
  while len(stream)<len(data):stream+=hashlib.sha256(key.encode()+nonce+counter.to_bytes(4,"big")).digest();counter+=1
  body=bytes(a^b for a,b in zip(data,stream));return "local:"+base64.b64encode(nonce+body+hmac.new(key.encode(),nonce+body,hashlib.sha256).digest()).decode("ascii")

def decrypt_password(ciphertext:str)->str:
 try:
  if ciphertext.startswith("dpapi:"):return _blob(base64.b64decode(ciphertext[6:]),False).decode()
  if not ciphertext.startswith("local:"):raise ValueError
  key=os.environ.get("SHENGSHU_ACCOUNT_KEY")
  if not key:raise RuntimeError
  raw=base64.b64decode(ciphertext[6:]);nonce,body,tag=raw[:16],raw[16:-32],raw[-32:]
  if not hmac.compare_digest(tag,hmac.new(key.encode(),nonce+body,hashlib.sha256).digest()):raise ValueError
  stream=b"";counter=0
  while len(stream)<len(body):stream+=hashlib.sha256(key.encode()+nonce+counter.to_bytes(4,"big")).digest();counter+=1
  return bytes(a^b for a,b in zip(body,stream)).decode()
 except Exception as exc:raise RuntimeError("账号凭据无法解密") from exc

def _value(key,value,spec):
 kind=spec.get("type","string");expected=_TYPES.get(kind)
 if expected is None or isinstance(value,bool)!=(kind=="boolean") or not isinstance(value,expected):raise ValueError(f"字段 {key} 需要 {kind}")
 return float(value) if kind=="float" else value

@dataclass(frozen=True)
class Account:
 id:str;name:str;enabled:bool=True;order:int=0;fields:dict[str,Any]=field(default_factory=dict);secret_fields:dict[str,str]=field(default_factory=dict)
 @property
 def username(self):return str(self.fields.get("login_name",""))
 @property
 def uuid(self):return str(self.fields.get("account_uuid",""))
 @property
 def server(self):return str(self.fields.get("server",""))
 @property
 def password_ciphertext(self):return self.secret_fields.get("login_password","")
 def public(self,definitions=None):
  definitions=definitions or LEGACY_DEFINITIONS
  def compat_value(key):
   return "" if definitions.get(key,{}).get("secret") else str(self.fields.get(key,""))
  return {"id":self.id,"name":self.name,"enabled":self.enabled,"order":self.order,
   "fields":{k:v for k,v in self.fields.items() if not definitions.get(k,{}).get("secret")},
   "secret_fields":{k:{"has_value":bool(self.secret_fields.get(k))} for k,s in definitions.items() if s.get("secret")},
   "username":compat_value("login_name"),"uuid":compat_value("account_uuid"),"server":compat_value("server"),"has_password":bool(self.password_ciphertext)}

class AccountStore:
 def __init__(self,path:Path):self.path=Path(path)
 def _document(self):
  raw=yaml.safe_load(self.path.read_text(encoding="utf-8")) if self.path.exists() else {};raw=raw if isinstance(raw,dict) else {}
  defs=dict(raw.get("field_definitions") or {})
  if raw.get("schema_version",1)==1:defs={**LEGACY_DEFINITIONS,**defs}
  return {"field_definitions":defs,"accounts":list(raw.get("accounts") or [])}
 @property
 def field_definitions(self):return self._document()["field_definitions"]
 def _read(self):
  result=[]
  for raw in self._document()["accounts"]:
   values=dict(raw.get("fields") or {});secrets=dict(raw.get("secret_fields") or {})
   for old,new in LEGACY_ALIASES.items():
    if old=="password":
     if raw.get("password_ciphertext") and new not in secrets:secrets[new]=str(raw["password_ciphertext"])
    elif old in raw and new not in values:values[new]=raw.get(old)
   result.append(Account(str(raw["id"]),str(raw.get("name") or raw["id"]),bool(raw.get("enabled",True)),int(raw.get("order",0)),values,secrets))
  return sorted(result,key=lambda a:(a.order,a.id))
 def _write(self,accounts,definitions=None):
  payload={"schema_version":2,"field_definitions":definitions if definitions is not None else self.field_definitions,"accounts":[{"id":a.id,"name":a.name,"enabled":a.enabled,"order":a.order,"fields":a.fields,"secret_fields":a.secret_fields} for a in accounts]}
  self.path.parent.mkdir(parents=True,exist_ok=True);temp=self.path.with_name("."+self.path.name+".tmp");temp.write_text(yaml.safe_dump(payload,allow_unicode=True,sort_keys=False),encoding="utf-8");os.replace(temp,self.path)
 def list(self):return self._read()
 def revision(self):
  text=self.path.read_text(encoding="utf-8") if self.path.exists() else "";return "sha256:"+hashlib.sha256(text.encode()).hexdigest()
 def save_field(self,raw,key=None):
  defs=self.field_definitions;field_key=key or str(raw.get("key",""));old=defs.get(field_key)
  if not _FIELD.fullmatch(field_key):raise ValueError("字段键必须使用小写字母、数字和下划线")
  kind=raw.get("type",old.get("type","string") if old else "string");label=str(raw.get("label",old.get("label","") if old else "")).strip()
  if kind not in _TYPES or not label:raise ValueError("字段显示名称或类型无效")
  spec={"label":label,"type":kind,"secret":bool(raw.get("secret",old.get("secret",False) if old else False)),"unique":bool(raw.get("unique",old.get("unique",False) if old else False))}
  if old and any(field_key in a.fields or field_key in a.secret_fields for a in self._read()) and (old.get("type","string"),bool(old.get("secret")))!=(kind,spec["secret"]):raise ValueError("字段已有值时不能修改类型或敏感属性")
  if spec["unique"]:
   values=[a.fields[field_key] for a in self._read() if a.fields.get(field_key) not in (None,"")]
   if len(values)!=len({json.dumps(v,sort_keys=True) for v in values}):raise ValueError("现有账号字段值不唯一")
  defs[field_key]=spec;self._write(self._read(),defs);return {"key":field_key,**spec}
 def remove_field(self,key):
  defs=self.field_definitions
  if key not in defs:raise FileNotFoundError("字段不存在")
  defs.pop(key);accounts=[Account(a.id,a.name,a.enabled,a.order,{k:v for k,v in a.fields.items() if k!=key},{k:v for k,v in a.secret_fields.items() if k!=key}) for a in self._read()];self._write(accounts,defs)
 def save(self,raw,account_id=None):
  accounts=self._read();defs=self.field_definitions;aid=account_id or str(raw.get("id") or uuid.uuid4().hex[:12]);name=str(raw.get("name","")).strip()
  if not _ID.fullmatch(aid):raise ValueError("账号 ID 必须使用小写字母、数字和连字符")
  if not name:raise ValueError("账号名称不能为空")
  old=next((a for a in accounts if a.id==aid),None);values=dict(old.fields if old else {});secrets=dict(old.secret_fields if old else {});supplied=dict(raw.get("fields") or {})
  for legacy,canonical in LEGACY_ALIASES.items():
   if legacy in raw and legacy!="password":supplied[canonical]=raw[legacy]
  secret_supplied=dict(raw.get("secret_values") or {})
  if "password" in raw:secret_supplied["login_password"]=raw["password"]
  unknown=(set(supplied)|set(secret_supplied))-set(defs)
  if unknown:raise ValueError("未知账号字段: "+", ".join(sorted(unknown)))
  for key,value in supplied.items():
   if defs[key].get("secret"):secret_supplied[key]=value
   elif value in (None,""):values.pop(key,None)
   else:values[key]=_value(key,value,defs[key])
  for key,value in secret_supplied.items():
   if not defs[key].get("secret"):raise ValueError(f"字段 {key} 不是敏感字段")
   if value is None:secrets.pop(key,None)
   elif value!="":secrets[key]=encrypt_password(json.dumps(_value(key,value,defs[key]),ensure_ascii=False))
  for key,spec in defs.items():
   if spec.get("unique") and values.get(key) not in (None,"") and any(a.id!=aid and a.fields.get(key)==values[key] for a in accounts):raise ValueError(f"字段 {spec['label']} 的值已存在")
  item=Account(aid,name,bool(raw.get("enabled",old.enabled if old else True)),int(raw.get("order",old.order if old else len(accounts))),values,secrets);accounts=[item if a.id==aid else a for a in accounts]
  if not any(a.id==aid for a in accounts):accounts.append(item)
  self._write(accounts);return item
 def remove(self,account_id):
  accounts=self._read()
  if not any(a.id==account_id for a in accounts):raise FileNotFoundError("账号不存在")
  self._write([a for a in accounts if a.id!=account_id])
 def credentials(self,account_id,required_fields=None):
  item=next((a for a in self._read() if a.id==account_id),None)
  if item is None:raise FileNotFoundError("账号不存在")
  wanted=None if required_fields is None else {str(key) for key in required_fields}
  result={key:value for key,value in item.fields.items() if wanted is None or key in wanted}
  for key,ciphertext in item.secret_fields.items():
   if wanted is None or key in wanted:result[key]=json.loads(decrypt_password(ciphertext))
  for legacy,canonical in LEGACY_ALIASES.items():
   if wanted is None or canonical in wanted or legacy in wanted:result[legacy]=result.get(canonical,"")
  return result
