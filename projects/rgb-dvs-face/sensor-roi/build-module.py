"""Replay the proven vendor module commands, writing only under this project.

Run in WSL Ubuntu. The kernel source/output and Android Clang are read-only
inputs. The existing generated headers and Module.symvers were copied into
sensor-roi/build before running this script.
"""
from pathlib import Path
import os
import shlex
import shutil
import subprocess

base=Path(__file__).resolve().parent
out=base/'build'
ext=out/'ext-ov5647'
kernel=Path('/home/ina/e850-kernel-src')
reference=Path('/home/ina/e850-kernel-out-merged')
toolchain=Path('/home/ina/e850-a13-build/prebuilts/clang/host/linux-x86/clang-r450784e')
out.mkdir(exist_ok=True)
ext.mkdir(exist_ok=True)
(out/'tmp').mkdir(exist_ok=True)
env=os.environ.copy()
env['TMPDIR']=str(out/'tmp')
env['CCACHE_DISABLE']='1'
env['PATH']=str(toolchain/'bin')+os.pathsep+env['PATH']
env['READELF']=str(toolchain/'bin/llvm-readelf')
env['NM']=str(toolchain/'bin/llvm-nm')
env['OBJDUMP']=str(toolchain/'bin/llvm-objdump')

for source in (base/'driver').iterdir():
    if source.name.endswith(('.h','.inc')) or source.name=='is-cis-ov5647.c':
        shutil.copy2(source,ext/source.name)

def reference_command(name):
    line=(reference/'ext-ov5647'/name).read_text().splitlines()[0]
    command=line.split(' := ',1)[1].split(';',1)[0]
    command=command.replace('/work/out',str(out)).replace('/work/kernel',str(kernel))
    command=command.replace('/work/prebuilts','/home/ina/e850-a13-build/prebuilts')
    return shlex.split(command)

def run(args,**kwargs):
    print('+',args[0], ' '.join(args[-4:]),flush=True)
    subprocess.run(args,cwd=out,env=env,check=True,**kwargs)

run(reference_command('.is-cis-ov5647.o.cmd'))
run(reference_command('.is-cis-ov5647.lto.o.cmd'))
run([str(reference/'scripts/mod/modpost'),'-m','-E','-o',str(ext/'Module.symvers'),
     '-e','-i',str(out/'Module.symvers'),'-T','-'],input=str(ext/'is-cis-ov5647.lto.o')+'\n',text=True)
run(reference_command('.is-cis-ov5647.mod.o.cmd'))
link=reference_command('.is-cis-ov5647.ko.cmd')
for index,arg in enumerate(link):
    if arg=='scripts/module.lds':
        link[index]=str(reference/'scripts/module.lds')
run(link)
script=ext/'is-cis-ov5647.lds'
with script.open('wb') as output:
    run(['perl',str(kernel/'scripts/generate_cfi_kallsyms.pl'),'--module',str(ext/'is-cis-ov5647.ko')],stdout=output)
if script.stat().st_size:
    # Match the original kernel's second CFI symbol-address link pass.
    args=link[:]
    args[args.index('-T')+1]=str(script)
    args[args.index('-o')+1]=str(ext/'is-cis-ov5647.tmp.ko')
    args=args[:args.index('-o')+2]+[str(ext/'is-cis-ov5647.ko')]
    run(args)
    (ext/'is-cis-ov5647.tmp.ko').replace(ext/'is-cis-ov5647.ko')
destination=base/'is-cis-ov5647-roi.ko'
shutil.copy2(ext/'is-cis-ov5647.ko',destination)
run(['aarch64-linux-gnu-readelf','-p','.modinfo',str(destination)])
print('BUILT',destination,flush=True)
