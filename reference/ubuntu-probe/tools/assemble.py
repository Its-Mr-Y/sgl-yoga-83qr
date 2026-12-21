from archive import *
import hashlib, shutil
live=P('../live');firm=P('fw/usr/lib/firmware');o=P('changes');o.mkdir(exist_ok=True)
cas=o/'casper';cas.mkdir(exist_ok=True);(o/'boot/grub').mkdir(parents=True,exist_ok=True)
shutil.copyfile(live/'grub.cfg',o/'boot/grub/grub.cfg');shutil.copyfile(next(P('pkg/boot').glob('vmlinuz*')),cas/'vmlinuz')
board=P('pkg')/F/K/'device-tree/qcom'/D
assert b'lenovo,yoga-slim7x-gen11' in board.read_bytes()
shutil.copyfile(board,cas/D)
idx={}
with tarfile.open('scratch.raw') as t:
    for entry in t: idx[entry.name]=t.extractfile(entry).read()
assert 'modules.alias.bin' in idx and len(idx['modules.dep'].splitlines())==8804
avail={P(l.split(':')[0]).name.split('.ko')[0].replace('-','_') for l in (idx['modules.dep']+idx['modules.builtin']).decode().splitlines()}
force='''qcom_hwspinlock spmi_pmic_arb qcom_spmi_pmic pinctrl_spmi_gpio pinctrl_glymur
qnoc_glymur gcc_glymur tcsrcc_glymur dispcc_glymur gpucc_glymur
qrtr qrtr_smd qcom_pd_mapper qcom_q6v5_pas pmic_glink pmic_glink_altmode
i2c_qcom_geni i2c_hid_of hid_generic phy_qcom_qmp_pcie
phy_qcom_m31_eusb2 phy_qcom_eusb2_repeater phy_qcom_qmp_combo
dwc3_qcom xhci_plat_hcd usb_storage uas panel_samsung_atna33xc20 phy_qcom_edp efivarfs'''.split()
assert set(force)<=avail,set(force)-avail
extra={}
for glob in ['qcom/glymur/soccp*','qcom/glymur/gen80100*','qcom/glymur/*.jsn','qcom/gen80100*','qcom/gen80000*','ath12k/WCN7850/hw2.0/*','qca/hmt*']:
    for f in firm.glob(glob):
        if f.is_file():extra[F+str(f.relative_to(firm))]=f.read_bytes()
for name in ('soccp.mbn.zst','soccp_dtb.mbn.zst'):
    extra[F+name]=extra[F+'qcom/glymur/'+name]
private=P('../83QR')
if private.exists():
    for name in ('qcadsp8480.mbn','adsp_dtbs.elf','qccdsp8480.mbn','cdsp_dtbs.elf'):
        data=(private/name).read_bytes();assert data.startswith(b'\x7fELF') and len(data)<128<<20
        extra[F+'qcom/glymur/LENOVO/83QR/'+name]=data
for doc in P('fw/usr/share/doc').glob('linux-firmware*/copyright'):
    (o/'notices').mkdir(exist_ok=True);shutil.copyfile(doc,o/'notices'/(doc.parent.name+'.txt'))
# Keep the exact archive metadata, hard links and device nodes for Casper userspace.
base=io.BytesIO(); dirs=set()
for n,h,b in readcpio(P('main.cpio').read_bytes()):
    if n.startswith('usr/lib/modules/') or n.startswith(F):continue
    if n=='conf/modules':b=('\n'.join(force)+'\n').encode()
    if n=='scripts/casper-bottom/ORDER':
        b=b.replace(b'/scripts/casper-bottom/13swap "$@"',b': # No automatic swap on live media')+b'/scripts/casper-bottom/yoga "$@" || panic "Yoga live layer failed"\n'
    if stat.S_ISDIR(h[1]):dirs.add(n)
    emit(base,n,b,header=h)
for n,b in sorted(extra.items()):
    for d in reversed(P(n).parents):
        if str(d) not in dirs and str(d)!='.':emit(base,str(d),mode=0o40755);dirs.add(str(d))
    emit(base,n,b)
for n,t in [('scripts/casper-bottom/yoga','setup'),('yoga-report','yoga-report'),('vm-check','vm-check')]:emit(base,n,(live/t).read_bytes(),0o100755)
finish(base)
meta=io.BytesIO()
for n,b in idx.items():emit(meta,M+'/'+n,b)
finish(meta)
# Compressed userspace followed by the already compressed modules and binary indexes.
with (cas/'initrd').open('wb') as out:
    z=zstd.ZstdCompressor(level=4)
    out.write(z.compress(base.getvalue()));out.write(bytes(-out.tell()%4))
    with open('modules.cpio','rb') as m:shutil.copyfileobj(m,out)
    out.write(z.compress(meta.getvalue()))
md5={l[34:]:l[:32] for l in P('old.md5').read_text().splitlines()}
for f in o.rglob('*'):
    if f.is_file() and f.name!='md5sum.txt':md5['./'+str(f.relative_to(o))]=hashlib.md5(f.read_bytes()).hexdigest()
(o/'md5sum.txt').write_text(''.join(f'{md5[n]}  {n}\n' for n in sorted(md5)))
print('New initrd:',(cas/'initrd').stat().st_size,'bytes, firmware files:',len(extra))
