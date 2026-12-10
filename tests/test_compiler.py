from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rs

def compile_body(body):
    return rs.compile_source("rs 0.1.0\n"+body)

def run(body):
    return rs.VM(compile_body(body)).run()

class Language(unittest.TestCase):
    def test_strict(self):
        with self.assertRaisesRegex(rs.Error, 'Expected num, got text'):
            compile_body('declare num i = "2"')
        with self.assertRaisesRegex(rs.Error, 'Expected bool, got num'):
            compile_body('if 1\n emit 0\nend')
        with self.assertRaisesRegex(rs.Error, 'Expected num, got text'):
            compile_body('if false\n declare num i = "2"\nend')

    def test_decimal(self):
        self.assertEqual(run('emit 0.1 + 0.2 == 0.3\nemit 1 / 8\nemit -2 * 3'), ['true','0.125','-6'])
        with self.assertRaisesRegex(rs.Error, 'DivisionByZero'):
            run('emit 1 / 0')

    def test_unicode_comments_and_operators(self):
        self.assertEqual(run('/// comment\nemit "日本語 /* not */" /* suffix */\nemit 8/2 // suffix\n/** c\n d */\nemit 4'), ['"日本語 /* not */"','4','4'])
        with self.assertRaisesRegex(rs.Error,'Unclosed block comment'):
            compile_body('/* end')

    def test_short_and_scope(self):
        self.assertEqual(run('if false and (1/0 == 0)\n emit 0\nelif true or (1/0 == 0)\n emit 1\nelse\n emit 2\nend'),['1'])
        with self.assertRaisesRegex(rs.Error,'Undefined variable'):
            compile_body('if true\n declare num i = 1\nend\nemit $i')

    def test_list_and_iteration(self):
        self.assertEqual(run('declare list<list<num>> a = [[1],[2,3],[]]\nfor list<num> b in $a\n emit $b\nend\nrepeat 2\n emit true\nend'),['[1]','[2,3]','[]','true','true'])
        with self.assertRaisesRegex(rs.Error,'List index out of range'):
            run('declare list<num> a = [1]\nemit $a[0.5]')

    def test_multirow(self):
        self.assertEqual(run('''declare list<num,text> scores = [[80,"alpha"], [95,"beta"]]
set scores = append($scores, [70,"gamma"])
emit $scores[0][1]
for (num n, text label) in $scores
 emit $n + 1
 emit $label
end'''),['"alpha"','81','"alpha"','96','"beta"','71','"gamma"'])
        for expression in ('[["a",1]]','[[1]]','[[1,"a",false]]'):
            with self.subTest(expression=expression), self.assertRaises(rs.Error):
                compile_body('declare list<num,text> a = '+expression)
        with self.assertRaisesRegex(rs.Error,'Column index'):
            compile_body('declare list<num,text> a = [[1,"a"]]\ndeclare num col = 0\nemit $a[0][$col]')

    def test_temporal(self):
        self.assertEqual(run('''emit 1000ms == 1s
emit 60s < 2m
emit date "2024-02-29"
emit datetime "2026-01-15T09:30:00+09:00" == datetime "2026-01-15T00:30:00Z"
emit datetime "2026-01-15T09:30:00+09:00"'''),['true','true','"2024-02-29"','true','"2026-01-15T00:30:00Z"'])
        for expression in ('date "2026-02-29"', 'datetime "2026-01-15T00:30:00"', '1s + 1'):
            with self.subTest(expression=expression), self.assertRaises(rs.Error):
                compile_body('emit '+expression)

    def test_function(self):
        self.assertEqual(run('''Function num one(val num n)
 return $n + 1
Function void bump(ref num n)
 set n = one($n)
 return
declare num q = 2
call bump(ref $q)
emit $q'''),['3'])
        with self.assertRaisesRegex(rs.Error,'Variable is read-only'):
            compile_body('Function num no(val num x)\n set x = 2\n return $x\nemit no(1)')
        with self.assertRaisesRegex(rs.Error,'Expected ref'):
            compile_body('Function void inc(ref num x)\n return\ncall inc(1)')
        with self.assertRaisesRegex(rs.Error,'writable variable'):
            compile_body('Function void inc(ref num x)\n return\nFunction void f(val num x)\n call inc(ref $x)\n return\ncall f(1)')
        with self.assertRaisesRegex(rs.Error,'Unexpected statement: return'):
            compile_body('Function void f()\n if true\n return\n end\n return\ncall f()')

    def test_class_value_copy_and_ref_rebind(self):
        self.assertEqual(run('''class Counter
 num value
 Function void bump(val num by)
  set self.value = $self.value + $by
  return
end
Function void update(val Counter cloned, ref Counter original)
 call $cloned.bump(10)
 emit $cloned.value
 set original = Counter(5)
 return
declare Counter counter = Counter(1)
call update($counter, ref $counter)
emit $counter.value'''),['11','5'])

    def test_graph_copy(self):
        self.assertEqual(run('''class Child
 num count
end
class Parent
 Child left
 Child right
end
Function void alias(val Parent a, val Parent b)
 set a.left.count = 9
 emit $a.right.count
 emit $b.right.count
 return
declare Child c = Child(2)
declare Parent p = Parent($c,$c)
call alias($p,$p)
emit $p.left.count'''),['9','2','2'])
        self.assertEqual(run('''class Node
 num value
 list<Node> children
end
Function void loop(val Node n)
 set n.value = 7
 emit $n.children[0].value
 return
declare Node n = Node(1,[])
set n.children = [$n]
call loop($n)
emit $n.value'''),['7','1'])

    def test_bad_nested_eof(self):
        with self.assertRaisesRegex(rs.Error,'Block nesting exceeds'):
            compile_body('if true\n' * 17)
        with self.assertRaisesRegex(rs.Error,'Whitespace inside type'):
            compile_body('declare n um value = 1')

    def test_outputs_bounded(self):
        with self.assertRaisesRegex(rs.Error,'Cannot emit a cyclic'):
            run('''class Node
 list<Node> children
end
declare Node n = Node([])
set n.children = [$n]
emit $n''')
        with self.assertRaisesRegex(rs.Error,'Call depth'):
            run('Function void loop()\n call loop()\n return\ncall loop()')
        with self.assertRaisesRegex(rs.Error,'Execution step limit'):
            run('repeat 1000\n repeat 1000\n  declare bool flag = true\n end\nend')
        
class Cli(unittest.TestCase):
    def cli(self,*args):
        return subprocess.run([sys.executable, str(ROOT/'rs.py'), *args],capture_output=True,text=True,encoding='utf-8')

    def test_check_compile_and_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'demo.rss'
            bc=Path(tmp)/'demo.rsbc'
            src.write_text('rs 0.1.0\nemit "日本語"\nemit 2', encoding='utf-8')
            self.assertIn('"diagnostics":[]',self.cli('check',str(src),'--json').stdout)
            self.assertEqual(self.cli('compile',str(src),'-o',str(bc)).returncode,0)
            self.assertTrue(bc.read_bytes().startswith(rs.MAGIC))
            self.assertEqual(self.cli('compile',str(src),'-o',str(bc)).returncode,0)
            self.assertEqual(self.cli('run',str(src)).stdout,self.cli('run',str(bc)).stdout)
            before=src.read_bytes()
            self.assertEqual(self.cli('compile',str(src),'-o',str(src)).returncode,1)
            self.assertEqual(src.read_bytes(),before)
            bc.write_text('arbitrary text',encoding='utf-8')
            self.assertEqual(self.cli('compile',str(src),'-o',str(bc)).returncode,1)
            self.assertEqual(bc.read_text(encoding='utf-8'),'arbitrary text')
            bad=self.cli('run',str(bc))
            self.assertEqual(bad.returncode,1)
            self.assertNotIn('Traceback',bad.stderr)

    def test_malformed_bytecode(self):
        import json
        good=compile_body('emit 1')
        with tempfile.TemporaryDirectory() as tmp:
            bc=Path(tmp)/'bad.rsbc'
            payloads=[]
            for ins in ([1,1,'UNKNOWN'],[1,1,'JMP',999], [1,1,'CONST','text','\ud800'],[1,1,'EMIT']):
                p=json.loads(json.dumps(good)); p['functions']['@main']['code'][0]=ins
                payloads.append(rs.MAGIC+json.dumps(p).encode())
            payloads += [rs.MAGIC+b'{"format":1,"format":1}',rs.MAGIC+b'['*10000,rs.MAGIC+b'\xff']
            for data in payloads:
                with self.subTest(payload=data[:100]):
                    bc.write_bytes(data)
                    bad=self.cli('run',str(bc))
                    self.assertEqual(bad.returncode,1)
                    self.assertNotIn('Traceback',bad.stderr)
                    self.assertEqual(bad.stdout,'')

if __name__=='__main__':
    unittest.main()
