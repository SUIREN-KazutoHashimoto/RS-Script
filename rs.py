#!/usr/bin/env python3
"""RS-Script alpha: source compiler and isolated stack bytecode VM."""
from __future__ import annotations

import argparse
import datetime as dt
import decimal
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

VERSION = "0.1.0-alpha.1"
LANG = "0.1.0"
MAGIC = b"RSBC\x00\x01\n"
LIMIT = 10_000
NUM = decimal.Context(prec=34, Emin=-6143, Emax=6144, rounding=decimal.ROUND_HALF_EVEN)
ID = r"[A-Za-z_][A-Za-z_0-9]*"
RESERVED = set("rs declare set emit call if elif else for in end repeat while break continue Function return class true false val ref num text bool time date datetime list void self append and or not".split())

class Error(Exception):
    def __init__(self, line, col, message):
        self.line, self.col, self.message = line, col, message
        super().__init__(message)
    def record(self):
        return dict(line=self.line, col=self.col, message=self.message)

@dataclass
class Line:
    no: int
    col: int
    text: str
    def fail(self, msg, offset=0):
        raise Error(self.no, self.col + offset, msg)

def uncomment(source):
    out = list(source)
    i, quote, start = 0, False, None
    while i < len(source):
        ch = source[i]
        if start is not None:
            if source.startswith('*/', i):
                out[i:i+2] = '  '
                i += 2
                start = None
                continue
            if ch not in '\r\n':
                out[i] = ' '
        elif quote:
            if ch == '\\' and i+1 < len(source) and source[i+1] not in '\r\n':
                i += 2
                continue
            if ch == '"' or ch in '\r\n':
                quote = False
        elif ch == '"':
            quote = True
        elif source.startswith('//', i):
            while i < len(source) and source[i] not in '\r\n':
                out[i] = ' '
                i += 1
            continue
        elif source.startswith('/*', i):
            start = i
            out[i:i+2] = '  '
            i += 2
            continue
        i += 1
    if start is not None:
        raise Error(source.count('\n', 0, start)+1, start-source.rfind('\n',0,start), 'Unclosed block comment')
    return ''.join(out)

NUMBER = r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"
DURATION = r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:ms|s|m|h)(?![A-Za-z_0-9])"
TOKEN = re.compile(r'\s+|"(?:[^"\\\r\n]|\\[^\r\n])*"|'+DURATION+'|'+NUMBER+'|'+ID+r'|==|!=|<=|>=|[$(),.\[\]+*/%<>-]')
PREC = {'or':1,'and':2,'==':3,'!=':3,'<':4,'<=':4,'>':4,'>=':4,'+':5,'-':5,'*':6,'/':6,'%':6}

class Expr:
    def __init__(self,line,text):
        self.line = line
        self.base = max(0,line.text.find(text))
        self.values = []
        i = 0
        while i < len(text):
            m=TOKEN.match(text,i)
            if not m: line.fail('Invalid expression token',self.base+i)
            t=m[0]
            if not t.isspace(): self.values.append((t,i))
            i=m.end()
        self.values.append(('',len(text)))
        self.i=0
    def peek(self): return self.values[self.i][0]
    def fail(self,msg): self.line.fail(msg,self.base+self.values[self.i][1])
    def take(self):
        t=self.peek()
        if not t: self.fail('Unexpected end of expression')
        self.i+=1
        return t
    def eat(self,x):
        if self.peek()==x:
            self.i+=1
            return True
        return False
    def need(self,x):
        if not self.eat(x): self.fail(f'Expected {x!r}')
    def name(self):
        t=self.peek()
        if not re.fullmatch(ID,t): self.fail('Expected identifier')
        return self.take()
    def items(self,close):
        out=[]
        if not self.eat(close):
            while True:
                out.append(self.expr(0))
                if self.eat(close): break
                self.need(',')
        return out
    def expr(self,minprec):
        t=self.take()
        if t in ('-','not'):
            a=('un',t,self.expr(7))
        elif t=='$':
            a=('var',self.name())
        elif t=='ref':
            self.need('$')
            a=('ref',self.name())
        elif t=='(':
            a=self.expr(0)
            self.need(')')
        elif t=='[': a=('list',self.items(']'))
        elif t.startswith('"'):
            try:
                obj=json.loads(t)
                obj.encode('utf-8')
            except (ValueError,UnicodeError):
                self.fail('Invalid text literal')
            a=('lit','text',obj)
        elif t in ('date','datetime'):
            encoded=self.take()
            if not encoded.startswith('"'): self.fail('Expected quoted ISO date or datetime')
            try:
                obj=json.loads(encoded)
                temporal(t,obj)
            except (ValueError,decimal.DecimalException): self.fail('Invalid date or datetime literal')
            a=('lit',t,obj)
        elif t[0].isdigit():
            if re.fullmatch(DURATION,t):
                try: temporal('time',t)
                except (ValueError,decimal.DecimalException): self.fail('Invalid duration literal')
                a=('lit','time',t)
            else:
                if len(t)>128: self.fail('Numeric literal exceeds limit')
                try: NUM.create_decimal(t)
                except decimal.DecimalException: self.fail('Numeric literal is outside range')
                a=('lit','num',t)
        elif t in ('true','false'): a=('lit','bool',t=='true')
        elif re.fullmatch(ID,t) and self.eat('('): a=('call',t,self.items(')'))
        else: self.fail('Expected expression')
        while True:
            tok=self.peek()
            if tok=='.':
                self.take()
                name=self.name()
                a=('method',a,name,self.items(')')) if self.eat('(') else ('field',a,name)
            elif tok=='[':
                self.take()
                idx=self.expr(0)
                self.need(']')
                a=('index',a,idx)
            elif tok in PREC and PREC[tok]>=minprec:
                self.take()
                a=('bin',tok,a,self.expr(PREC[tok]+1))
            else: return a
    def parse(self):
        a=self.expr(0)
        if self.peek(): self.fail('Unexpected token after expression')
        return a

def ident(line, name):
    if not re.fullmatch(ID,name) or name in RESERVED:
        line.fail(f'Invalid or reserved identifier: {name}')
    return name

def split_commas(raw):
    parts=[]; depth=0; start=0
    for i,ch in enumerate(raw):
        if ch=='<': depth+=1
        elif ch=='>': depth-=1
        elif ch==',' and depth==0:
            parts.append(raw[start:i]); start=i+1
    return parts+[raw[start:]]

def split_type(line, t, classes, allow_void=False):
    if re.search(r'[A-Za-z_0-9]\s+[A-Za-z_0-9]',t): line.fail('Whitespace inside type identifier')
    t=re.sub(r'\s+','',t)
    if len(t)>200: line.fail('Type is too long')
    if t in {'num','text','bool','time','date','datetime'} or t in classes or (t=='void' and allow_void): return t
    if t.startswith('list<') and t.endswith('>'):
        parts=split_commas(t[5:-1])
        if not 1<=len(parts)<=32: line.fail('Lists allow at most 32 columns')
        return 'list<'+','.join(split_type(line,x,classes) for x in parts)+'>'
    line.fail(f'Unknown or invalid type: {t}')

def element_type(t):
    columns=split_commas(t[5:-1])
    return columns[0] if len(columns)==1 else 'row<'+','.join(columns)+'>'

@dataclass
class Fun:
    line: Line
    name: str
    owner: str | None
    result: str
    params: list
    body: list
    ret: Line

class Parse:
    def __init__(self,source):
        if len(source.encode('utf-8')) > 256*1024: raise Error(1,1,'Source exceeds 256 KiB')
        if '\r' in source.replace('\r\n',''): raise Error(1,1,'Expected LF or CRLF line endings')
        self.lines=[]
        for i, raw in enumerate(uncomment(source).split('\n'),1):
            if len(raw.encode('utf-8'))>8192: raise Error(i,1,'Line exceeds 8 KiB')
            if raw.strip(): self.lines.append(Line(i,len(raw)-len(raw.lstrip())+1,raw.strip()))
        if len(self.lines)>1000: raise Error(1,1,'More than 1000 nonempty source lines')
        if not self.lines or self.lines[0].text != 'rs '+LANG:
            raise Error(1,1,f'Expected version header: rs {LANG}')
        self.i=1
        self.classes={}
        self.funcs={}
        self.callables={}
        self.loops=0

    def curr(self):
        return self.lines[self.i] if self.i<len(self.lines) else None
    def pop(self):
        a=self.curr()
        if a is None: raise Error(self.lines[-1].no,1,'Unexpected end of source')
        self.i+=1
        return a
    def expect(self,word):
        a=self.pop()
        if a.text!=word: a.fail(f'Expected {word!r}')
        return a
    @staticmethod
    def head(l): return l.text.split(None,1)[0]
    def function(self, owner=None):
        l=self.pop()
        m=re.fullmatch(r'Function\s+(.+?)\s+('+ID+r')\s*\((.*)\)',l.text)
        if not m: l.fail('Expected Function <type> name(<val|ref> <type> <name>, ...)')
        res,name,raw=m.groups()
        ident(l,name)
        key=f'{owner}.{name}' if owner else name
        if key in self.funcs or (not owner and key in self.classes):
            l.fail(f'Duplicate declaration: {key}')
        params=[]
        seen=set()
        if raw.strip():
            for item in split_commas(raw):
                x=re.fullmatch(r'\s*(val|ref)\s+(.+?)\s+('+ID+r')\s*',item)
                if not x: l.fail('Every parameter needs val/ref, a type and an identifier')
                mode,typ,n=x.groups()
                ident(l,n)
                if n in seen: l.fail(f'Duplicate parameter: {n}')
                seen.add(n)
                params.append((mode,typ,n))
        if len(params)>32: l.fail('More than 32 parameters')
        body=self.block({'return'},0)
        r=self.pop()
        if self.head(r)!='return': r.fail('Expected function return')
        self.funcs[key]=Fun(l,name,owner,res,params,body,r)
    def classdef(self):
        l=self.pop()
        m=re.fullmatch(r'class\s+('+ID+r')',l.text)
        if not m: l.fail('Expected class name (inheritance is not supported)')
        name=ident(l,m[1])
        if name in self.classes or name in self.funcs: l.fail(f'Duplicate declaration: {name}')
        fields={}
        self.classes[name]=fields
        while self.curr() and self.curr().text!='end':
            if self.head(self.curr())=='Function':
                self.function(name)
                continue
            f=self.pop()
            m=re.fullmatch(r'(.+?)\s+('+ID+r')',f.text)
            if not m: f.fail('Expected <type> <field>, Function or end in class')
            typ,n=m.groups()
            ident(f,n)
            if n in fields: f.fail(f'Duplicate field: {n}')
            fields[n]=(typ,f)
            if len(fields)>32: f.fail('More than 32 fields')
        self.expect('end')
    def block(self, stop, depth):
        if depth>16: (self.curr() or self.lines[-1]).fail('Block nesting exceeds limit')
        body=[]
        while self.curr() and self.head(self.curr()) not in stop:
            l=self.pop()
            k=self.head(l)
            rest=l.text[len(k):].strip()
            if k=='if':
                if not rest: l.fail('Expected if condition')
                arms=[(l,rest,self.block({'elif','else','end'},depth+1))]
                while self.curr() and self.head(self.curr())=='elif':
                    e=self.pop()
                    cond=e.text[4:].strip()
                    if not cond: e.fail('Expected elif condition')
                    arms.append((e,cond,self.block({'elif','else','end'},depth+1)))
                default=[]
                if self.curr() and self.head(self.curr())=='else':
                    self.expect('else')
                    default=self.block({'end'},depth+1)
                self.expect('end')
                body.append(('if',l,arms,default))
            elif k=='for':
                row=re.fullmatch(r'\(([^()]*)\)\s+in\s+(.+)',rest)
                if row:
                    cols=[]
                    for c in split_commas(row[1]):
                        m=re.fullmatch(r'\s*(.+?)\s+('+ID+r')\s*',c)
                        if not m: l.fail('Expected typed names in for row')
                        cols.append(m.groups())
                    if not 2<=len(cols)<=32: l.fail('Expected 2-32 typed columns in row')
                    body.append(('row-for',l,cols,row[2],self.block({'end'},depth+1)))
                else:
                    m=re.fullmatch(r'(.+?)\s+('+ID+r')\s+in\s+(.+)',rest)
                    if not m: l.fail('Expected for <type> name in <list expression>')
                    body.append(('for',l,*m.groups(),self.block({'end'},depth+1)))
                self.expect('end')
            elif k=='repeat':
                if not rest: l.fail('Expected repeat count')
                body.append(('repeat',l,rest,self.block({'end'},depth+1)))
                self.expect('end')
            elif k in ('declare','set','emit','call'):
                body.append((k,l,rest))
            else:
                l.fail(f'Unexpected statement: {k}')
        return body
    def parse(self):
        while self.curr() and self.head(self.curr()) in {'class','Function'}:
            if self.head(self.curr())=='class': self.classdef()
            else: self.function()
        body=self.block(set(),0)
        for cls, fields in self.classes.items():
            self.classes[cls]={n:split_type(l,t,self.classes) for n,(t,l) in fields.items()}
        for k,f in self.funcs.items():
            if f.owner and f.name in self.classes[f.owner]:
                f.line.fail(f'A method and a field cannot share the name {f.name}')
            f.result=split_type(f.line,f.result,self.classes,True)
            f.params=[(m,split_type(f.line,t,self.classes),n) for m,t,n in f.params]
        if not body:
            raise Error(self.lines[-1].no,1,'Expected at least one top-level statement')
        return body

class Builder:
    def __init__(self,parser,func):
        self.p,self.func=parser,func
        self.code=[]
        self.scopes=[{}]
        self.slots=0
        if func:
            if func.owner: self.add(func.line,'self',func.owner,False)
            for m,t,n in func.params: self.add(func.line,n,t,m=='ref')
    def add(self,l,n,t,mutable):
        if any(n in s for s in self.scopes): l.fail(f'Variable already declared: {n}')
        s=self.slots
        self.slots+=1
        self.scopes[-1][n]=(s,t,mutable)
        return s
    def lookup(self,l,n):
        for sc in reversed(self.scopes):
            if n in sc: return sc[n]
        l.fail(f'Undefined variable: {n}')
    def op(self,l,k,*args):
        i=len(self.code)
        self.code.append([l.no,l.col,k,*args])
        return i
    def patch(self,i): self.code[i][-1]=len(self.code)
    def match(self,l,actual,expected):
        if expected is not None and actual!=expected: l.fail(f'Expected {expected}, got {actual}')
        return actual
    def val(self,l,code,want=None):
        tree=Expr(l,code).parse()
        return self.match(l,self.expr(l,tree,want),want)
    def expr(self,l,a,want=None):
        k=a[0]
        if k=='lit':
            self.op(l,'CONST',a[1],a[2])
            return a[1]
        if k=='var':
            s,t,_=self.lookup(l,a[1]); self.op(l,'LOAD',s); return t
        if k=='ref':
            l.fail('ref is valid only for an explicit ref parameter')
        if k=='field':
            t=self.expr(l,a[1])
            if a[2] not in self.p.classes.get(t,{}): l.fail(f'{t} has no field {a[2]}')
            self.op(l,'GET',a[2]); return self.p.classes[t][a[2]]
        if k=='index':
            t=self.expr(l,a[1])
            if t.startswith('row<'):
                cols=split_commas(t[4:-1])
                x=a[2]
                if x[:2]!=('lit','num') or not re.fullmatch(r'[0-9]{1,2}',x[2]) or int(x[2])>=len(cols):
                    l.fail('Column index must be an in-range integer literal')
                typ=cols[int(x[2])]
            elif t.startswith('list<'):
                typ=element_type(t)
            else:
                l.fail('Only lists can be indexed')
            self.match(l,self.expr(l,a[2],'num'),'num')
            self.op(l,'INDEX'); return typ
        if k=='list':
            if want and want.startswith('row<'):
                cols=split_commas(want[4:-1])
                if len(cols)!=len(a[1]): l.fail(f'Expected a row with {len(cols)} columns')
                for item,typ in zip(a[1],cols): self.match(l,self.expr(l,item,typ),typ)
                self.op(l,'LIST',len(cols)); return want
            expect=element_type(want) if want and want.startswith('list<') else None
            if not a[1] and expect is None: l.fail('An empty list needs a known element type')
            if len(a[1])>1000: l.fail('List exceeds 1000 items')
            for item in a[1]:
                t=self.match(l,self.expr(l,item,expect),expect)
                if expect is None: expect=t
            self.op(l,'LIST',len(a[1])); return want if want and want.startswith('list<') else f'list<{expect}>'
        if k=='un':
            t='num' if a[1]=='-' else 'bool'
            self.match(l,self.expr(l,a[2],t),t)
            self.op(l,'UN',a[1]); return t
        if k=='bin':
            op=a[1]
            if op in ('and','or'):
                self.match(l,self.expr(l,a[2],'bool'),'bool')
                j=self.op(l,'SHORT',op,-1)
                self.match(l,self.expr(l,a[3],'bool'),'bool')
                self.patch(j); return 'bool'
            left=self.expr(l,a[2])
            self.match(l,self.expr(l,a[3],left),left)
            if op in ('==','!=') and left in ('text','bool','num','time','date','datetime'): t='bool'
            elif op in ('<','<=','>','>=') and left in ('num','text','time','date','datetime'): t='bool'
            elif op=='+' and left in ('num','text'): t=left
            elif op in ('-','*','/','%') and left=='num': t=left
            else: l.fail(f'Invalid operands for {op}: {left}')
            self.op(l,'BIN',op)
            return t
        if k in ('call','method'):
            return self.invoke(l,a,False,want)
        raise AssertionError(k)
    def invoke(self,l,a,statement,want=None):
        recv=a[0]=='method'
        if recv:
            owner=self.expr(l,a[1]); key=f'{owner}.{a[2]}'; args=a[3]
        elif a[0]=='call':
            key,args=a[1:]
        else: l.fail('call requires a void function or method')
        if not recv and key=='append':
            if statement or len(args)!=2: l.fail('append expects a list and one item')
            t=self.expr(l,args[0],want)
            if not t.startswith('list<'): l.fail('append expects a list first')
            e=element_type(t)
            self.match(l,self.expr(l,args[1],e),e)
            self.op(l,'APPEND'); return t
        if not recv and key in self.p.classes:
            fields=self.p.classes[key]
            if statement or len(fields)!=len(args): l.fail(f'{key} constructor expects {len(fields)} values')
            for t,arg in zip(fields.values(),args): self.match(l,self.expr(l,arg,t),t)
            self.op(l,'NEW',key)
            return key
        f=self.p.funcs.get(key)
        if f is None: l.fail(f'Unknown function or method: {key}')
        if (f.result=='void')!=statement:
            l.fail('Use call for void, and an expression for a value-returning function')
        if len(args)!=len(f.params): l.fail(f'{key} expects {len(f.params)} arguments')
        for (mode,typ,_),arg in zip(f.params,args):
            if mode=='ref':
                if arg[0]!='ref': l.fail('Expected ref $variable')
                s,t,mutable=self.lookup(l,arg[1])
                self.match(l,t,typ)
                if not mutable: l.fail('ref requires a writable variable')
                self.op(l,'REF',s)
            else:
                self.match(l,self.expr(l,arg,typ),typ)
                self.op(l,'CLONE')
        self.op(l,'CALL',key)
        return f.result
    def block(self,body,scoped=True):
        if scoped: self.scopes.append({})
        for k,l,*a in body:
            if k=='declare':
                m=re.fullmatch(r'(.+?)\s+('+ID+r')\s*=\s*(.+)',a[0])
                if not m: l.fail('Expected declare <type> <name> = <value>')
                typ,n,src=m.groups()
                t=split_type(l,typ,self.p.classes)
                ident(l,n)
                self.val(l,src,t)
                self.op(l,'STORE',self.add(l,n,t,True))
            elif k=='set':
                m=re.fullmatch(r'(\$?'+ID+r'(?:\.'+ID+r')*)\s*=\s*(.+)',a[0])
                if not m: l.fail('Expected set <variable or field> = <value>')
                path,src=m.groups(); names=path.lstrip('$').split('.')
                s,t,w=self.lookup(l,names[0])
                if len(names)==1:
                    if not w: l.fail('Variable is read-only')
                    self.val(l,src,t); self.op(l,'STORE',s)
                else:
                    self.op(l,'LOAD',s)
                    for i,n in enumerate(names[1:],1):
                        if n not in self.p.classes.get(t,{}): l.fail(f'{t} has no field {n}')
                        t=self.p.classes[t][n]
                        if i<len(names)-1: self.op(l,'GET',n)
                    self.val(l,src,t); self.op(l,'PUT',names[-1])
            elif k=='emit':
                self.val(l,a[0]); self.op(l,'EMIT')
            elif k=='call':
                self.invoke(l,Expr(l,a[0]).parse(),True)
            elif k=='if':
                arms,default=a; jumps=[]
                for line,cond,chunk in arms:
                    self.val(line,cond,'bool')
                    j=self.op(line,'FALSE',-1); self.block(chunk)
                    jumps.append(self.op(line,'JMP',-1)); self.patch(j)
                self.block(default)
                for j in jumps: self.patch(j)
            elif k in ('for','row-for','repeat'):
                self.scopes.append({})
                it=self.slots; self.slots+=1
                if k=='for':
                    typ,n,src,chunk=a
                    typ=split_type(l,typ,self.p.classes)
                    ident(l,n); self.val(l,src,f'list<{typ}>')
                    slot=self.add(l,n,typ,False)
                elif k=='row-for':
                    cols,src,chunk=a
                    cols=[(split_type(l,t,self.p.classes),ident(l,n)) for t,n in cols]
                    self.val(l,src,'list<'+','.join(t for t,n in cols)+'>')
                    slot=self.slots; self.slots+=1
                    row_slots=[self.add(l,n,t,False) for t,n in cols]
                else:
                    src,chunk=a; self.val(l,src,'num'); slot=self.slots; self.slots+=1
                    self.op(l,'RANGE')
                self.op(l,'ITER',it)
                top=len(self.code)
                j=self.op(l,'NEXT',it,slot,-1)
                if k=='row-for': self.op(l,'UNPACK',slot,row_slots)
                self.block(chunk)
                self.op(l,'JMP',top); self.patch(j)
                self.scopes.pop()
        if scoped: self.scopes.pop()
    def build(self,body):
        self.block(body,False)
        if self.func:
            f=self.func
            src=f.ret.text[6:].strip()
            if f.result=='void':
                if src: f.ret.fail('void function must use bare return')
            else:
                if not src: f.ret.fail('Expected return value')
                self.val(f.ret,src,f.result)
            self.op(f.ret,'RET',f.result!='void')
        else:
            self.op(self.p.lines[-1],'HALT')
        return {'locals':self.slots,'params':len(self.func.params)+bool(self.func.owner) if self.func else 0,'code':self.code}

def compile_source(source):
    p=Parse(source)
    body=p.parse()
    compiled={k:Builder(p,f).build(f.body) for k,f in p.funcs.items()}
    compiled['@main']=Builder(p,None).build(body)
    return {'language':LANG,'format':1,'classes':{k:list(v) for k,v in p.classes.items()},'functions':compiled}

# Bytecode loading only accepts a bounded, versioned data format, never executable
# Python objects. Execution is confined to the computations below.
ARITY = {
    'CONST':2,'LOAD':1,'STORE':1,'REF':1,'CLONE':0,'GET':1,'PUT':1,
    'INDEX':0,'LIST':1,'APPEND':0,'NEW':1,'UN':1,'BIN':1,'SHORT':2,
    'CALL':1,'EMIT':0,'FALSE':1,'JMP':1,'RANGE':0,'ITER':1,'NEXT':3,
    'RET':1,'HALT':0,'UNPACK':2,
}

def bad(msg='Malformed RS bytecode'):
    raise Error(1,1,msg)

def verify_bytecode(p):
    if not isinstance(p,dict) or set(p)!={'language','format','classes','functions'}:
        bad()
    if p['language']!=LANG or type(p['format']) is not int or p['format']!=1:
        bad('Unsupported RS bytecode version')
    classes,fs=p['classes'],p['functions']
    if not isinstance(classes,dict) or not isinstance(fs,dict) or '@main' not in fs or len(classes)>1000 or len(fs)>1000: bad()
    for name, fields in classes.items():
        if not re.fullmatch(ID,name) or not isinstance(fields,list) or len(fields)>32 or any(not isinstance(f,str) or not re.fullmatch(ID,f) for f in fields) or len(fields)!=len(set(fields)):
            bad()
    for name,f in fs.items():
        if name!='@main' and not re.fullmatch(ID+r'(?:\.'+ID+r')?',name): bad()
        if not isinstance(f,dict) or set(f)!={'locals','params','code'}: bad()
        n,q,code=f['locals'],f['params'],f['code']
        if type(n) is not int or type(q) is not int or not 0<=q<=min(n,33) or n>2000 or not isinstance(code,list) or not 1<=len(code)<=20000:
            bad()
        if name=='@main' and q!=0: bad()
        for ins in code:
            if not isinstance(ins,list) or len(ins)<3: bad()
            line,col,op,*x=ins
            if type(line) is not int or type(col) is not int or not 1<=line<=300000 or not 1<=col<=8193 or not isinstance(op,str) or ARITY.get(op)!=len(x): bad()
            if op in {'JMP','FALSE','SHORT','NEXT'} and (type(x[-1]) is not int or not 0<=x[-1]<len(code)): bad()
            slots=x[:2] if op=='NEXT' else x if op in {'LOAD','STORE','REF','ITER'} else []
            if op=='UNPACK':
                if not isinstance(x[1],list) or not 2<=len(x[1])<=32: bad()
                slots=[x[0],*x[1]]
            if any(type(s) is not int or not 0<=s<n for s in slots): bad()
            if op=='CONST':
                t,v=x
                if t=='num':
                    if not isinstance(v,str) or len(v)>128 or not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?',v): bad()
                    try: NUM.create_decimal(v)
                    except decimal.DecimalException: bad()
                elif t=='text':
                    if not isinstance(v,str) or len(v)>8192: bad()
                    try: v.encode('utf-8')
                    except UnicodeError: bad()
                elif t=='bool':
                    if type(v) is not bool: bad()
                elif t in ('time','date','datetime'):
                    if not isinstance(v,str): bad()
                    try: temporal(t,v)
                    except (ValueError,decimal.DecimalException): bad()
                else: bad()
            if op=='LIST' and (type(x[0]) is not int or not 0<=x[0]<=1000): bad()
            if op in ('GET','PUT') and (not isinstance(x[0],str) or not re.fullmatch(ID,x[0])): bad()
            if op=='NEW' and (not isinstance(x[0],str) or x[0] not in classes): bad()
            if op=='CALL' and (not isinstance(x[0],str) or x[0] not in fs or x[0]=='@main'): bad()
            if op=='SHORT' and x[0] not in ('and','or'): bad()
            if op=='UN' and x[0] not in ('not','-'): bad()
            if op=='BIN' and x[0] not in ('==','!=','<','<=','>','>=','+','-','*','/','%'): bad()
            if op=='RET' and (type(x[0]) is not bool or name=='@main'): bad()
            if op=='HALT' and name!='@main': bad()
        if code[-1][2]!=('HALT' if name=='@main' else 'RET'): bad()
        if any(ins[2] in ('HALT','RET') for ins in code[:-1]): bad()
    for f in fs.values():
        check_stack(f['code'],classes,fs)
    return p

def check_stack(code,classes,funcs):
    # Verify reachable stack heights at control-flow joins before executing.
    heights={0:0}
    queue=[0]
    while queue:
        pc=queue.pop()
        height=heights[pc]
        _,_,op,*args=code[pc]
        pops, pushes=0,0
        if op in ('CONST','LOAD','REF'): pushes=1
        elif op in ('STORE','EMIT','ITER','FALSE','SHORT'): pops=1
        elif op in ('CLONE','GET','UN','RANGE'): pops=pushes=1
        elif op in ('INDEX','APPEND','BIN'): pops,pushes=2,1
        elif op=='PUT': pops=2
        elif op=='LIST': pops,pushes=args[0],1
        elif op=='NEW': pops,pushes=len(classes[args[0]]),1
        elif op=='CALL':
            target=funcs[args[0]]
            pops,pushes=target['params'],int(target['code'][-1][3])
        elif op=='RET': pops=int(args[0])
        new=height-pops+pushes
        if height<pops or new>1000: bad('Invalid RS bytecode stack height')
        if op in ('RET','HALT'):
            if new!=0: bad('Invalid RS bytecode terminal stack height')
            edges=[]
        elif op=='JMP': edges=[(args[0],new)]
        elif op=='FALSE': edges=[(pc+1,new),(args[0],new)]
        elif op=='SHORT': edges=[(pc+1,new),(args[1],height)]
        elif op=='NEXT': edges=[(pc+1,new),(args[2],new)]
        else: edges=[(pc+1,new)]
        for nxt,h in edges:
            if nxt>=len(code): bad()
            if nxt in heights:
                if heights[nxt]!=h: bad('Inconsistent RS bytecode stack height')
            else:
                heights[nxt]=h; queue.append(nxt)

@dataclass
class Obj:
    cls: str
    fields: dict
@dataclass
class Cell:
    value: object = None

@dataclass(frozen=True)
class Temporal:
    kind: str
    value: object

def temporal(kind, text):
    if len(text)>128: raise ValueError('Temporal literal exceeds limit')
    if kind=='time':
        m=re.fullmatch(r'((?:0|[1-9][0-9]*)(?:\.[0-9]+)?)(ms|s|m|h)',text)
        if m is None: raise ValueError('Invalid duration')
        value=NUM.multiply(NUM.create_decimal(m[1]),decimal.Decimal({'ms':'0.001','s':'1','m':'60','h':'3600'}[m[2]]))
    elif kind=='date':
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',text): raise ValueError('Invalid date')
        value=dt.date.fromisoformat(text)
    else:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)',text):
            raise ValueError('Invalid datetime')
        try: value=dt.datetime.fromisoformat(text.replace('Z','+00:00')).astimezone(dt.timezone.utc)
        except OverflowError: raise ValueError('Datetime UTC normalization is outside range') from None
    return Temporal(kind,value)

def clone(value,budget):
    """One independent copy per val, with graph identity preserved within it."""
    memo={}
    def visit(v,level):
        if level>128: raise ValueError('Clone nesting exceeds limit')
        if type(v) in (bool,str,decimal.Decimal,Temporal): return v
        if id(v) in memo: return memo[id(v)]
        budget[0]-=1
        if budget[0]<0: raise ValueError('Clone budget exceeded')
        if isinstance(v,Obj):
            result=Obj(v.cls,{})
            memo[id(v)]=result
            for key,item in v.fields.items(): result.fields[key]=visit(item,level+1)
            return result
        if type(v) is list:
            result=[]
            memo[id(v)]=result
            result.extend(visit(item,level+1) for item in v)
            return result
        raise ValueError('Value cannot be cloned')
    return visit(value,0)

def compact(v, budget):
    remaining=budget
    parts=[]
    active=set()
    def add(text):
        nonlocal remaining
        remaining-=len(text.encode('utf-8'))
        if remaining<0: raise ValueError('Output exceeds 256 KiB')
        parts.append(text)
    def item(x,depth):
        if depth>64: raise ValueError('Output nesting exceeds limit')
        if type(x) is decimal.Decimal: add(str(x).lower())
        elif type(x) in (str,bool): add(json.dumps(x,ensure_ascii=False,separators=(',',':')))
        elif type(x) is Temporal:
            value=x.value
            if x.kind=='time': value=str(value).lower()+'s'
            else: value=value.isoformat().replace('+00:00','Z')
            add(json.dumps(value))
        elif type(x) is list or isinstance(x,Obj):
            if id(x) in active: raise ValueError('Cannot emit a cyclic object or list')
            active.add(id(x))
            obj=isinstance(x,Obj)
            add('{' if obj else '[')
            pairs=x.fields.items() if obj else enumerate(x)
            for i,(k,value) in enumerate(pairs):
                if i: add(',')
                if obj: add(json.dumps(k)+':')
                item(value,depth+1)
            add('}' if obj else ']')
            active.remove(id(x))
        else: raise ValueError('Cannot emit this value')
    item(v,0)
    return ''.join(parts)

def binary(op,a,b):
    if op in ('+','-','*','/','%'):
        if op=='+' and type(a) is str and type(b) is str:
            if len(a)+len(b)>262144: raise ValueError('Text exceeds limit')
            return a+b
        if type(a) is not decimal.Decimal or type(b) is not decimal.Decimal: raise TypeError()
        return {'+':NUM.add,'-':NUM.subtract,'*':NUM.multiply,'/':NUM.divide,'%':NUM.remainder}[op](a,b)
    if type(a) is Temporal and type(b) is Temporal:
        if a.kind!=b.kind: raise TypeError()
        a,b=a.value,b.value
    if type(a) is not type(b) or type(a) not in (str,bool,decimal.Decimal,dt.date,dt.datetime): raise TypeError()
    if op=='==': return a==b
    if op=='!=': return a!=b
    if type(a) is bool: raise TypeError()
    if op=='<': return a<b
    if op=='<=': return a<=b
    if op=='>': return a>b
    if op=='>=': return a>=b
    raise ValueError('Unknown binary operator')

class VM:
    def __init__(self,p):
        self.p=verify_bytecode(p)
        self.steps=LIMIT
        self.clone_budget=[10000]
        self.outputs=[]
        self.out_bytes=0
    def run(self):
        self.frame('@main',[],0)
        return self.outputs
    def frame(self,name,args,depth):
        if depth>32: raise ValueError('Call depth exceeds limit')
        f=self.p['functions'][name]
        if len(args)!=f['params']: raise ValueError('Invalid call arity')
        locals_=[x if isinstance(x,Cell) else Cell(x) for x in args]
        locals_ += [Cell() for _ in range(f['locals']-len(locals_))]
        pc=0; s=[]
        code=f['code']
        def take(n):
            if not 0<=n<=len(s): raise IndexError()
            if not n: return []
            v=s[-n:]
            del s[-n:]
            return v
        while pc<len(code):
            line,col,k,*a=code[pc]
            pc+=1
            self.steps-=1
            if self.steps<0: raise Error(line,col,'Execution step limit exceeded')
            try:
                if k=='CONST':
                    if a[0]=='num': v=NUM.create_decimal(a[1])
                    elif a[0] in ('time','date','datetime'): v=temporal(a[0],a[1])
                    else: v=a[1]
                    s.append(v)
                elif k=='LOAD':
                    v=locals_[a[0]].value
                    if v is None: raise ValueError('Read of uninitialized slot')
                    s.append(v)
                elif k=='STORE':
                    v=s.pop()
                    if isinstance(v,Cell): raise TypeError()
                    locals_[a[0]].value=v
                elif k=='REF': s.append(locals_[a[0]])
                elif k=='CLONE': s.append(clone(s.pop(),self.clone_budget))
                elif k=='GET':
                    o=s.pop()
                    if not isinstance(o,Obj): raise TypeError()
                    s.append(o.fields[a[0]])
                elif k=='PUT':
                    v=s.pop()
                    o=s.pop()
                    if not isinstance(o,Obj) or a[0] not in o.fields or isinstance(v,Cell): raise TypeError()
                    o.fields[a[0]]=v
                elif k=='INDEX':
                    i=s.pop()
                    xs=s.pop()
                    if type(xs) is not list or type(i) is not decimal.Decimal: raise TypeError()
                    if i<0 or i!=i.to_integral_value() or i>=len(xs): raise ValueError('List index out of range or not a nonnegative integer')
                    s.append(xs[int(i)])
                elif k=='LIST': s.append(take(a[0]))
                elif k=='APPEND':
                    v=s.pop(); xs=s.pop()
                    if type(xs) is not list: raise TypeError()
                    if len(xs)>=1000: raise ValueError('List exceeds 1000 items')
                    s.append(xs+[v])
                elif k=='NEW':
                    ns=self.p['classes'][a[0]]
                    s.append(Obj(a[0],dict(zip(ns,take(len(ns))))))
                elif k=='UN':
                    v=s.pop()
                    if a[0]=='not' and type(v) is bool: s.append(not v)
                    elif a[0]=='-' and type(v) is decimal.Decimal: s.append(NUM.minus(v))
                    else: raise TypeError()
                elif k=='BIN':
                    v=s.pop(); u=s.pop(); s.append(binary(a[0],u,v))
                elif k in ('FALSE','SHORT'):
                    v=s.pop()
                    if type(v) is not bool: raise TypeError()
                    if k=='FALSE' and not v: pc=a[0]
                    if k=='SHORT' and (v if a[0]=='or' else not v):
                        s.append(v); pc=a[1]
                elif k=='JMP': pc=a[0]
                elif k=='RANGE':
                    n=s.pop()
                    if type(n) is not decimal.Decimal: raise TypeError()
                    if not 0<=n<=1000 or n!=n.to_integral_value(): raise ValueError('repeat needs an integer from 0 to 1000')
                    s.append(range(int(n)))
                elif k=='ITER':
                    v=s.pop()
                    if type(v) not in (range,list): raise TypeError()
                    locals_[a[0]].value=iter(v)
                elif k=='NEXT':
                    try: locals_[a[1]].value=next(locals_[a[0]].value)
                    except StopIteration: pc=a[2]
                elif k=='UNPACK':
                    row=locals_[a[0]].value
                    if type(row) is not list or len(row)!=len(a[1]): raise TypeError()
                    for slot,value in zip(a[1],row): locals_[slot].value=value
                elif k=='CALL':
                    result=self.frame(a[0],take(self.p['functions'][a[0]]['params']),depth+1)
                    if result is not None: s.append(result)
                elif k=='EMIT':
                    v=compact(s.pop(),262143-self.out_bytes)
                    self.out_bytes+=len(v.encode('utf-8'))+1
                    if self.out_bytes>262144 or len(self.outputs)>=1000: raise ValueError('Output exceeds limit')
                    self.outputs.append(v)
                elif k=='RET':
                    result=s.pop() if a[0] else None
                    if s: raise ValueError('Unexpected values on bytecode stack at return')
                    return result
                elif k=='HALT':
                    if s: raise ValueError('Unexpected values on bytecode stack at halt')
                    return None
                if len(s)>1000: raise ValueError('Bytecode stack exceeds limit')
            except decimal.DecimalException as e:
                raise Error(line,col,'Numeric evaluation failed: '+type(e).__name__) from None
            except (TypeError,IndexError,KeyError,AttributeError):
                raise Error(line,col,'Invalid bytecode evaluation') from None
            except ValueError as e:
                raise Error(line,col,str(e)) from None
        raise Error(1,1,'Bytecode ended without a return or halt')

def read_source(path):
    with path.open('rb') as f: raw=f.read(262145)
    if len(raw)>262144: raise Error(1,1,'Source exceeds 256 KiB')
    try: return raw.decode('utf-8-sig')
    except UnicodeDecodeError: raise Error(1,1,'Source must be valid UTF-8') from None

def from_artifact(path):
    with path.open('rb') as f: raw=f.read(2*1024*1024+1)
    if len(raw)>2*1024*1024 or not raw.startswith(MAGIC):
        bad('Invalid or unsupported RS bytecode header')
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result: bad()
            result[k]=v
        return result
    try: result=json.loads(raw[len(MAGIC):].decode('utf-8'),object_pairs_hook=unique)
    except (UnicodeError,ValueError,RecursionError): bad()
    return verify_bytecode(result)

def write_artifact(path,p):
    data=MAGIC+json.dumps(verify_bytecode(p),ensure_ascii=True,separators=(',',':'),allow_nan=False).encode('ascii')
    if len(data)>2*1024*1024: bad('Bytecode exceeds 2 MiB')
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.rsbc-',delete=False) as f:
            temp=Path(f.name)
            f.write(data)
        temp.replace(path)
    finally:
        if temp is not None: temp.unlink(missing_ok=True)

def main(argv=None):
    parser=argparse.ArgumentParser(prog='rs')
    parser.add_argument('--version',action='version',version=f'RS-Script {VERSION} (language {LANG}, bytecode 1)')
    sub=parser.add_subparsers(dest='action',required=True)
    check=sub.add_parser('check'); check.add_argument('path',type=Path); check.add_argument('--json',action='store_true')
    cc=sub.add_parser('compile'); cc.add_argument('path',type=Path); cc.add_argument('-o','--output',type=Path)
    go=sub.add_parser('run'); go.add_argument('path',type=Path)
    a=parser.parse_args(argv)
    try:
        if a.action=='run' and a.path.suffix.lower()=='.rsbc':
            p=from_artifact(a.path)
        else:
            p=verify_bytecode(compile_source(read_source(a.path)))
        if a.action=='check' and a.json: print('{"diagnostics":[]}')
        if a.action=='compile':
            output=a.output or a.path.with_suffix('.rsbc')
            if output.suffix.lower()!='.rsbc' or output.is_symlink() or output.resolve()==a.path.resolve():
                raise Error(1,1,'Output must be a separate, non-symlink .rsbc file')
            if output.exists():
                if not output.is_file():
                    raise Error(1,1,'Output already exists and is not a regular file')
                try: from_artifact(output)
                except Error: raise Error(1,1,'Refusing to replace a file that is not recognized RS bytecode') from None
            write_artifact(output,p)
        elif a.action=='run':
            for line in VM(p).run():
                if hasattr(sys.stdout,'buffer'):
                    sys.stdout.buffer.write((line+'\n').encode('utf-8'))
                else: print(line)
        return 0
    except (Error,OSError,RecursionError) as e:
        if not isinstance(e,Error):
            e=Error(1,1,'Source or bytecode nesting exceeds limit' if isinstance(e,RecursionError) else str(e))
        if a.action=='check' and a.json:
            print(json.dumps({'diagnostics':[e.record()]},ensure_ascii=True))
        else:
            print(f'{a.path}:{e.line}:{e.col}: {e.message}',file=sys.stderr)
        return 1

if __name__=='__main__':
    sys.exit(main())
