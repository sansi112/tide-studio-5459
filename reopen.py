import bpy as b,sys,os,json,math,hashlib
from pathlib import Path as P
a=sys.argv[sys.argv.index('--')+1:];root=P(a[0]).resolve();proof=len(a)>1
def check_file(p):
 b.ops.wm.open_mainfile(filepath=str(p));s=b.context.scene
 assert b.app.version[:3]==(4,5,3)
 assert not b.data.libraries and not b.data.texts
 for path in b.utils.blend_paths(absolute=True,packed=False):
  if path:assert P(path).exists(),path
 assert (s.render.resolution_x,s.render.resolution_y,s.render.resolution_percentage,s.render.fps,s.render.fps_base)==(1920,1080,100,24,1)
 return s
def printpass(*x):print('PASS',*x,flush=True)
def gpu():
 u=b.context.preferences.addons['cycles'].preferences;u.compute_device_type='OPTIX'
 for d in u.get_devices_for_type('OPTIX'):d.use=d.type=='OPTIX'
def still(f,key):
 s.frame_set(f);s.render.filepath=str(out/(key+'.png'));b.ops.render.render(write_still=True)
for j in range(1,4):
 sn=f'SH0{j}';s=check_file(root/'01_project'/(sn+'.blend'))
 assert s.render.filepath.replace(chr(92),'/')=='//../04_render/'+sn+'/' and s.camera.animation_data and s.render.engine=='CYCLES' and s.cycles.samples==12 and s.view_settings.view_transform=='AgX'
 assert s.render.image_settings.color_depth=='16' and s.render.image_settings.color_mode=='RGB' and s.render.image_settings.file_format=='PNG'
 assert s.frame_start==1 and s.frame_end==240
 assert all(not f.filepath or f.filepath=='<builtin>' or f.packed_file for f in b.data.fonts)
 assert all(im.type=='RENDER_RESULT' or im.source in ['GENERATED','VIEWER'] or im.packed_file for im in b.data.images)
 rig=next(o for o in s.objects if o.type=='ARMATURE');assert rig.animation_data and len(rig.pose.bones)>1
 pc=s.rigidbody_world.point_cache;assert pc.is_baked and pc.frame_start==0 and pc.frame_end==241 and not pc.use_disk_cache
 pl=s.objects['Seat'];s.frame_set(0);hi=pl.matrix_world.translation.z
 for f in [1,120,240]:
  s.frame_set(f);assert hi>pl.matrix_world.translation.z and abs(pl.matrix_world.translation.z+pl.dimensions.z/2)<.001
 assert all(len(me.vertices)>0 and len(me.polygons)>0 for me in b.data.meshes)
 printpass(sn,'meshes',len(b.data.meshes),'materials',len(b.data.materials),'bones',len(rig.pose.bones),'camera keys',len(s.camera.animation_data.action.fcurves[0].keyframe_points),'cache',pc.frame_start,pc.frame_end,'Cycles',s.cycles.samples,s.view_settings.view_transform)
 if proof:
  gpu();out=P(a[1]);out.mkdir(exist_ok=True,parents=True)
  for f in [1,120,240]:still(f,sn+'_'+str(f))
  if j==1:
   s.frame_set(120)
   c=s.camera;old=c.location.copy();c.location.x+=1.31;c.keyframe_insert('location',frame=120)
   sh=next(v for v in pl.active_material.node_tree.nodes if v.type=='BSDF_PRINCIPLED')
   sh.inputs['Base Color'].default_value=(.58,.021,.025,1)
   with b.context.temp_override(point_cache=pc):b.ops.ptcache.free_bake()
   s.frame_set(0)
   with b.context.temp_override(point_cache=pc):b.ops.ptcache.bake(bake=True)
   s.frame_set(120);assert pc.is_baked and abs(c.location.x-old.x)>1
   still(120,'Altered');printpass('scratch edit Seat base color + camera.X key + rigid body rebake',pc.is_baked)
   s=check_file(root/'01_project'/'SH01.blend');s.frame_set(120);assert (s.camera.location-old).length<.0001 and s.rigidbody_world.point_cache.is_baked
   gpu();still(120,'Reverted');printpass('source reopened and frame 120 restored')
s=check_file(root/'05_edit'/'Master.blend');assert s.frame_end==720 and s.view_settings.view_transform=='Standard'
seq=sorted(s.sequence_editor.strips,key=lambda x:(x.channel,x.frame_start));assert len(seq)==4
for j,st in enumerate(seq[:3]):
 assert st.type=='IMAGE' and st.directory.startswith('//') and st.frame_final_duration==240 and st.frame_final_start==1+240*j
 for k,el in enumerate(st.elements,1):
  assert (P(b.path.abspath(st.directory))/el.filename).resolve()==(root/'04_render'/('SH0'+str(j+1))/f'{k:04d}.png').resolve()
  assert (P(b.path.abspath(st.directory))/el.filename).is_file()
 assert len(st.elements)==240
assert seq[3].sound.filepath.startswith('//') and seq[3].frame_final_duration==720
printpass('VSE 3 x 240 images + 720 frames of audio, relative paths, 1920x1080 24fps')

