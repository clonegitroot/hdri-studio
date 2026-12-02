# SPDX-License-Identifier: GPL-3.0-or-later

bl_info = {'name':'HDRI Studio','author':'OpenAI','version':(1,0,5),'blender':(4,0,0),'location':'View3D > Sidebar > HDRI Studio','category':'Lighting'}
import bpy, bpy.utils.previews, os, math, random
from bpy.props import *
from mathutils import Vector
from math import sin, cos, pi

_cache = {}
_keys = []
EXT = {'.hdr','.exr','.pic'}
TAG = 'hdri_studio_owned'

def prefs():
    return bpy.context.preferences.addons[__package__ or __name__].preferences

def entries(s, context):
    return _cache.get(s.folder, (None, []))[1]

def image(path):
    path = os.path.realpath(bpy.path.abspath(path))
    old = set(bpy.data.images)
    im = bpy.data.images.load(path, check_existing=True)
    if im not in old: im[TAG] = True
    return im

def clean():
    for im in list(bpy.data.images):
        if im.get(TAG) and im.users == 0: bpy.data.images.remove(im)

def projection(s, im):
    if s.projection != 'AUTO': return s.projection
    w,h = im.size
    return 'MIRROR_BALL' if h and abs(w/h-1)<.15 else 'EQUIRECTANGULAR'

# Estimate scene-linear irradiance divided by pi for a horizontal diffuse floor.
_irr_cache = {}
def adjusted_rgb(rgb, s):
    import numpy as np
    rgb=np.maximum(rgb,0)
    # Blender HSV saturation scales distance from the maximum component.
    peak=rgb.max(axis=-1,keepdims=True)
    rgb=np.maximum(peak+(rgb-peak)*s.saturation,0)
    return np.power(rgb,s.gamma)*np.array(s.tint)

def sync_sun_visibility(s, scene):
    # Only manage lamps created by this add-on; preserve user-created lights.
    for obj in scene.objects:
        if obj.type=='LIGHT' and obj.data.type=='SUN' and obj.get(TAG):
            obj.hide_render = not s.use_sun
            obj.hide_viewport = not s.use_sun

def floor_compensation(s, scene):
    import numpy as np
    w=scene.world
    e=w.node_tree.nodes.get('HDRI Lighting') if w and w.use_nodes else None
    if not e or not e.image: return (1,1,1)
    im=e.image; width,height=im.size
    if not width or not height: return (1,1,1)
    proj=projection(s,im)
    key=(im.as_pointer(),width,height,proj,s.gamma,s.saturation,tuple(s.tint))
    if key not in _irr_cache:
        pixels=np.empty(len(im.pixels),dtype=np.float32); im.pixels.foreach_get(pixels)
        a=pixels.reshape(height,width,im.channels)
        # Sample a regular grid, retaining the solid-angle weighting of the projection.
        ys=np.linspace(0,height-1,min(height,512),dtype=int)
        xs=np.linspace(0,width-1,min(width,1024),dtype=int)
        rgb=adjusted_rgb(a[ys[:,None],xs[None,:],:3],s)
        u=(xs[None,:]+.5)/width; v=(ys[:,None]+.5)/height
        if proj=='EQUIRECTANGULAR':
            theta=(v-.5)*pi
            weights=np.maximum(np.sin(theta),0)*np.cos(theta)*np.ones_like(u)
        else:
            x=2*u-1; z=2*v-1; q=x*x+z*z
            weights=np.where(q<=1,np.maximum(2*z*np.sqrt(np.maximum(0,1-q)),0),0)
        irr=(rgb*weights[...,None]).sum(axis=(0,1))/max(float(weights.sum()),1e-10)
        if len(_irr_cache)>12: _irr_cache.clear()
        _irr_cache[key]=irr
    irr=_irr_cache[key]*s.strength
    for obj in scene.objects:
        if s.use_sun and obj.type=='LIGHT' and obj.data.type=='SUN' and obj.get(TAG) and not obj.hide_render:
            d=obj.matrix_world.to_quaternion() @ Vector((0,0,1))
            irr=irr+np.array(obj.data.color)*obj.data.energy*max(0,d.z)/pi
    return tuple(float(x) for x in np.clip(1/np.maximum(irr,.02),.02,50))

GROUND_TAG = 'hdri_studio_ground_dome'

def remove_ground(scene):
    for obj in list(scene.objects):
        if not obj.get(GROUND_TAG):
            continue
        mesh = obj.data
        materials = list(mesh.materials)
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        for mat in materials:
            if mat and mat.get(GROUND_TAG) and mat.users == 0:
                bpy.data.materials.remove(mat)

def sync_ground(s, scene, src):
    # The world remains the original, infinitely distant lighting source.
    # Cycles camera visibility isolates the finite dome from all other rays.
    if not s.ground or src is None or scene.render.engine != 'CYCLES':
        remove_ground(scene)
        return
    h = max(0.01, s.ground_height)
    r = max(s.ground_radius, h * 1.01)
    obj = next((o for o in scene.objects if o.get(GROUND_TAG)), None)
    b = min(s.ground_bevel, (r+h)*0.45)
    signature = f'v103:{h:.9g}:{r:.9g}:{s.ground_level:.9g}:{b:.9g}'
    if obj is None or obj.get('geometry_signature') != signature:
        remove_ground(scene)
        # Revolve a circular fillet tangent to the sphere and flat floor.
        segments, rings = 128, 64
        profile = []
        if b > 1e-6:
            cz = -h+b
            cr = math.sqrt(max(0.0, (r-b)**2-cz**2))
            angle = math.atan2(cz,cr)
            limit = pi/2-angle
        else:
            limit = math.acos(-h/r)
        for j in range(1,rings+1):
            t = limit*j/rings
            profile.append((r*sin(t),r*cos(t),1.0))
        if b > 1e-6:
            for j in range(1,17):
                f=j/16
                t=angle+(-pi/2-angle)*f
                # Sky emission fades out smoothly over the rounded corner.
                weight=1-f*f*(3-2*f)
                profile.append((cr+b*cos(t),cz+b*sin(t),weight))
        else:
            profile[-1]=(profile[-1][0],-h,0.0)
        verts=[(0.0,0.0,r)]; weights=[1.0]
        for rad,z,weight in profile:
            verts.extend((rad*cos(2*pi*i/segments),rad*sin(2*pi*i/segments),z) for i in range(segments))
            weights.extend([weight]*segments)
        faces=[(0,1+(i+1)%segments,1+i) for i in range(segments)]
        for j in range(len(profile)-1):
            a=1+j*segments; k=a+segments
            faces.extend((a+i,a+(i+1)%segments,k+(i+1)%segments,k+i) for i in range(segments))
        center=len(verts); verts.append((0.0,0.0,-h)); weights.append(0.0)
        a=1+(len(profile)-1)*segments
        faces.extend((center,a+i,a+(i+1)%segments) for i in range(segments))
        mesh = bpy.data.meshes.new('HDRI Studio Ground Mesh')
        mesh.from_pydata(verts, [], faces); mesh.update()
        attr=mesh.attributes.new('hdri_sky_weight','FLOAT','POINT')
        attr.data.foreach_set('value',weights)
        for poly in mesh.polygons: poly.use_smooth=True
        obj = bpy.data.objects.new('HDRI Studio Ground Dome',mesh)
        scene.collection.objects.link(obj)
        obj[GROUND_TAG] = True
        obj['geometry_signature'] = signature
        obj.hide_select = True
        obj.location = (0,0,s.ground_level+h)
        obj.visible_camera = True
        for attr in ('visible_diffuse','visible_glossy','visible_transmission','visible_volume_scatter','visible_shadow'):
            setattr(obj,attr,False)
        mat = bpy.data.materials.new('HDRI Studio Ground Background')
        mat[GROUND_TAG] = True; mat.use_nodes = True
        mesh.materials.append(mat)
    mat = obj.data.materials[0]
    n = mat.node_tree.nodes; l = mat.node_tree.links; n.clear()
    def make(kind,name,x,y=0):
        a=n.new(kind); a.label=name; a.location=(x,y); return a
    tc=make('ShaderNodeTexCoord','Capture-relative direction',-800)
    tc.object=obj
    m=make('ShaderNodeMapping','HDRI rotation',-580)
    m.vector_type='POINT'; m.inputs['Rotation'].default_value[2]=-s.rotation
    l.new(tc.outputs['Object'],m.inputs['Vector'])
    e=make('ShaderNodeTexEnvironment','Projected HDRI',-350)
    e.image=src; e.projection=projection(s,src)
    l.new(m.outputs['Vector'],e.inputs['Vector'])
    color=e.outputs['Color']
    if s.background_mode=='SAME':
        hsv=make('ShaderNodeHueSaturation','Saturation',-100,200)
        hsv.inputs['Saturation'].default_value=s.saturation; l.new(color,hsv.inputs['Color'])
        gamma=make('ShaderNodeGamma','Gamma',100,200)
        gamma.inputs['Gamma'].default_value=s.gamma; l.new(hsv.outputs['Color'],gamma.inputs['Color'])
        tint=make('ShaderNodeMixRGB','Tint',300,200)
        tint.blend_type='MULTIPLY'; tint.inputs[0].default_value=1; tint.inputs[2].default_value=(*s.tint,1)
        l.new(gamma.outputs['Color'],tint.inputs[1]); color=tint.outputs[0]
    em=make('ShaderNodeEmission','Camera-only sky',520,200)
    em.inputs['Strength'].default_value=s.background_strength; l.new(color,em.inputs['Color'])
    gain=make('ShaderNodeVectorMath','Ground exposure',520,-100)
    gain.operation='SCALE'; gain.inputs['Scale'].default_value=s.background_strength*s.ground_gain
    l.new(color,gain.inputs[0])
    diffuse=make('ShaderNodeBsdfDiffuse','Non-emissive shadow receiving floor',750,-100)
    if s.ground_auto_color:
        comp=make('ShaderNodeVectorMath','Inverse estimated illumination',710,-300)
        comp.operation='MULTIPLY'; comp.inputs[1].default_value=floor_compensation(s,scene)
        l.new(gain.outputs['Vector'],comp.inputs[0]); l.new(comp.outputs['Vector'],diffuse.inputs['Color'])
    else: l.new(gain.outputs['Vector'],diffuse.inputs['Color'])
    attr=make('ShaderNodeAttribute','Rounded sky transition',520,-350)
    attr.attribute_name='hdri_sky_weight'
    mix=make('ShaderNodeMixShader','Ground / Sky',980,100)
    if s.ground_preserve_sky: l.new(attr.outputs['Fac'],mix.inputs[0])
    else: mix.inputs[0].default_value=0
    l.new(diffuse.outputs[0],mix.inputs[1]); l.new(em.outputs[0],mix.inputs[2])
    out=make('ShaderNodeOutputMaterial','Output',1200); l.new(mix.outputs[0],out.inputs['Surface'])

def world(s, context, im=None):
    scene = context.scene
    if scene.world is None or not scene.world.get(TAG) or scene.world.users > 1:
        w = bpy.data.worlds.new('HDRI Studio World'); w[TAG] = True
        scene.world = w
    w = scene.world; w.use_nodes = True
    n = w.node_tree.nodes; l = w.node_tree.links
    if im is None:
        old = n.get('HDRI Lighting')
        if old is not None: im = old.image
    if im is None: return
    n.clear()
    def node(t,name,x,y):
        a=n.new(t); a.name=name; a.label=name; a.location=(x,y); return a
    def link(a,out,b,inp): l.new(a.outputs[out],b.inputs[inp])
    def vec(op,name,x,y,a=None,b=None):
        q=node('ShaderNodeVectorMath',name,x,y); q.operation=op
        for i,v in enumerate((a,b)):
            if v is not None:
                if isinstance(v,bpy.types.NodeSocket): l.new(v,q.inputs[i])
                else: q.inputs[i].default_value=v
        return q
    def scalar(op,name,x,y,a,b):
        q=node('ShaderNodeMath',name,x,y); q.operation=op
        for i,v in enumerate((a,b)):
            if isinstance(v,bpy.types.NodeSocket): l.new(v,q.inputs[i])
            else: q.inputs[i].default_value=v
        return q.outputs[0]
    tc=node('ShaderNodeTexCoord','World Direction',-1200,400)
    def mapdir(sock,name,y):
        m=node('ShaderNodeMapping',name,-650,y); m.vector_type='POINT'; m.inputs['Rotation'].default_value[2]=-s.rotation
        l.new(sock,m.inputs['Vector']); return m.outputs['Vector']
    direction=tc.outputs['Generated']
    # Use native World environment coordinates for both shader branches.
    def env(sock,name,y,src,proj):
        e=node('ShaderNodeTexEnvironment',name,-400,y); e.image=src; e.projection=proj; l.new(sock,e.inputs['Vector']); return e
    e=env(mapdir(direction,'Environment Rotation',400),'HDRI Lighting',400,im,projection(s,im))
    hsv=node('ShaderNodeHueSaturation','Saturation',-100,400); hsv.inputs['Saturation'].default_value=s.saturation; link(e,'Color',hsv,'Color')
    g=node('ShaderNodeGamma','Gamma',120,400); g.inputs['Gamma'].default_value=s.gamma; link(hsv,'Color',g,'Color')
    tint=node('ShaderNodeMixRGB','Tint',340,400); tint.blend_type='MULTIPLY'; tint.inputs[0].default_value=1; tint.inputs[2].default_value=(*s.tint,1); link(g,'Color',tint,1)
    light=node('ShaderNodeBackground','Lighting',580,400); light.inputs['Strength'].default_value=s.strength; link(tint,0,light,'Color')
    bg=node('ShaderNodeBackground','Camera Background',580,0); bg.inputs['Strength'].default_value=s.background_strength
    if s.background_mode=='COLOR': bg.inputs['Color'].default_value=(*s.background_color,1)
    else:
        src=im
        if s.background_mode=='IMAGE' and s.background_path:
            try: src=image(s.background_path)
            except Exception: pass
        sock=direction
        be=env(mapdir(sock,'Background Rotation',-200),'HDRI Background',-200,src,projection(s,src)); link(be,'Color',bg,'Color')
        if s.background_mode=='SAME': link(tint,0,bg,'Color')
    ray=node('ShaderNodeLightPath','Camera Ray',580,-300)
    mix=node('ShaderNodeMixShader','Camera / Lighting',850,300); link(ray,'Is Camera Ray',mix,0); link(light,0,mix,1); link(bg,0,mix,2)
    out=node('ShaderNodeOutputWorld','World Output',1080,300); link(mix,0,out,'Surface')
    sync_sun_visibility(s, scene)
    sync_ground(s, scene, src if s.background_mode != 'COLOR' else None)
    if s.auto_cleanup: clean()

def update_sun(s,context):
    if context and context.scene:
        sync_sun_visibility(s,context.scene)
        update(s,context)

def update(s,context):
    if context and context.scene and context.scene.world and context.scene.world.get(TAG):
        world(s,context)

def select(s,context):
    if not s.choice or not os.path.isfile(s.choice): return
    try: world(s,context,image(s.choice))
    except Exception as e: print('HDRI Studio:',e)

class Favorite(bpy.types.PropertyGroup):
    path: StringProperty(subtype='DIR_PATH')
class Preferences(bpy.types.AddonPreferences):
    bl_idname=__package__ or __name__
    favorites: CollectionProperty(type=Favorite)
    def draw(self,context): self.layout.label(text='Favorite folders are managed in HDRI Studio.')
class Settings(bpy.types.PropertyGroup):
    folder: StringProperty(subtype='DIR_PATH')
    recursive: BoolProperty(default=True)
    choice: EnumProperty(items=entries,update=select)
    projection: EnumProperty(items=[('AUTO','Auto',''),('EQUIRECTANGULAR','Equirectangular',''),('MIRROR_BALL','Mirror Ball','')],update=update)
    rotation: FloatProperty(subtype='ANGLE',update=update)
    strength: FloatProperty(default=1,min=0,update=update)
    gamma: FloatProperty(default=1,min=.01,max=5,update=update)
    saturation: FloatProperty(default=1,min=0,max=2,update=update)
    tint: FloatVectorProperty(subtype='COLOR',size=3,default=(1,1,1),min=0,max=1,update=update)
    background_mode: EnumProperty(items=[('SAME','HDRI',''),('COLOR','Solid Color',''),('IMAGE','Separate Image','')],update=update)
    background_path: StringProperty(subtype='FILE_PATH',update=update)
    background_color: FloatVectorProperty(subtype='COLOR',size=3,default=(.1,.1,.1),min=0,max=1,update=update)
    background_strength: FloatProperty(default=1,min=0,update=update)
    use_sun: BoolProperty(name='Use Additional Sun', description='Optional extra directional light; HDRI-only lighting is recommended', default=False, update=update_sun)
    ground: BoolProperty(name='Ground Projection (Cycles)',update=update)
    ground_height: FloatProperty(name='Capture Height',default=1.6,min=.01,subtype='DISTANCE',update=update)
    ground_level: FloatProperty(name='Ground Level',default=0,subtype='DISTANCE',update=update)
    ground_radius: FloatProperty(name='Dome Radius',default=25,min=.1,subtype='DISTANCE',update=update)
    ground_bevel: FloatProperty(name='Ground Bevel',description='Radius of the rounded floor-to-dome transition',default=2.0,min=0,subtype='DISTANCE',update=update)
    ground_auto_color: BoolProperty(name='Compensate Ground Lighting',description='Estimate inverse HDRI irradiance (plus optional Sun) to preserve the projected floor color',default=True,update=update)
    ground_gain: FloatProperty(name='Ground Brightness',description='Adjust diffuse ground color to compensate for relighting',default=1,min=0,max=20,update=update)
    ground_preserve_sky: BoolProperty(name='Preserve Sky Appearance',description='Keep the upper sky camera-only and blend into the non-emissive floor; disable for an entirely diffuse dome',default=True,update=update)
    auto_cleanup: BoolProperty(default=True)

class Scan(bpy.types.Operator):
    bl_idname='hdristudio.scan'; bl_label='Scan Folder'
    def execute(self,context):
        s=context.scene.hdri_studio; root=bpy.path.abspath(s.folder)
        if not os.path.isdir(root): self.report({'ERROR'},'Choose a valid folder'); return {'CANCELLED'}
        paths=[]
        for base,dirs,files in os.walk(root):
            paths.extend(os.path.realpath(os.path.join(base,f)) for f in files if os.path.splitext(f)[1].lower() in EXT)
            if not s.recursive: break
        paths=sorted(set(paths),key=str.casefold)
        pc=bpy.utils.previews.new(); items=[]
        for i,p in enumerate(paths):
            try: icon=pc.load(p,p,'IMAGE').icon_id
            except Exception: icon=0
            items.append((p,os.path.basename(p),p,icon,i))
        # Keep enum strings alive until unregister; old preview collections freed there.
        _cache[s.folder]=(pc,items); _history.append((pc,items))
        if items: s.choice=items[0][0]
        self.report({'INFO'},f'{len(items)} HDR images found'); return {'FINISHED'}
_history=[]
class Cycle(bpy.types.Operator):
    bl_idname='hdristudio.cycle'; bl_label='Choose HDRI'
    mode: EnumProperty(items=[('PREV','Previous',''),('NEXT','Next',''),('RANDOM','Random','')])
    def execute(self,context):
        s=context.scene.hdri_studio; paths=[x[0] for x in entries(s,context)]
        if not paths: return {'CANCELLED'}
        i=paths.index(s.choice) if s.choice in paths else 0
        s.choice=random.choice([p for p in paths if p!=s.choice] or paths) if self.mode=='RANDOM' else paths[(i+(1 if self.mode=='NEXT' else -1))%len(paths)]
        return {'FINISHED'}
class Fav(bpy.types.Operator):
    bl_idname='hdristudio.favorite'; bl_label='Favorite Folder'
    action: EnumProperty(items=[('ADD','Add',''),('OPEN','Open',''),('REMOVE','Remove','')]); index:IntProperty()
    def execute(self,context):
        s=context.scene.hdri_studio; f=prefs().favorites
        if self.action=='ADD':
            p=os.path.realpath(bpy.path.abspath(s.folder))
            if not os.path.isdir(p): return {'CANCELLED'}
            if not any(x.path==p for x in f): f.add().path=p
        elif 0<=self.index<len(f):
            if self.action=='REMOVE': f.remove(self.index)
            else: s.folder=f[self.index].path; return bpy.ops.hdristudio.scan()
        return {'FINISHED'}
class Cleanup(bpy.types.Operator):
    bl_idname='hdristudio.cleanup'; bl_label='Clean Unused HDRIs'
    def execute(self,context): clean(); return {'FINISHED'}
class Sun(bpy.types.Operator):
    bl_idname='hdristudio.sun'; bl_label='Align Sun to HDRI'
    def execute(self,context):
        s=context.scene.hdri_studio; w=context.scene.world
        if not s.use_sun:
            self.report({'INFO'}, 'Enable Use Additional Sun first; HDRI-only lighting is active')
            return {'CANCELLED'}
        e=w.node_tree.nodes.get('HDRI Lighting') if w and w.use_nodes else None
        if not e or not e.image: return {'CANCELLED'}
        im=e.image; width,height=im.size
        if not width or not height: return {'CANCELLED'}
        import numpy as np
        pixels=np.empty(len(im.pixels),dtype=np.float32); im.pixels.foreach_get(pixels)
        a=pixels.reshape(height,width,im.channels); step=max(1,max(width,height)//2048)
        rgb=a[::step,::step,:3]; lum=rgb @ np.array([.2126,.7152,.0722],dtype=np.float32)
        if projection(s,im)=='MIRROR_BALL':
            yy,xx=np.ogrid[:lum.shape[0],:lum.shape[1]]; lum=np.where(((xx*step+.5)/width*2-1)**2+((yy*step+.5)/height*2-1)**2<=1,lum,-np.inf)
        y,x=np.unravel_index(np.nanargmax(lum),lum.shape); u=(x*step+.5)/width; v=(y*step+.5)/height
        if projection(s,im)=='EQUIRECTANGULAR':
            phi=(.5-u)*2*pi; theta=(v-.5)*pi; d=Vector((cos(theta)*cos(phi),cos(theta)*sin(phi),sin(theta)))
        else:
            nx=2*u-1; nz=2*v-1; ny=-math.sqrt(max(0,1-nx*nx-nz*nz)); normal=Vector((nx,ny,nz)); view=Vector((0,-1,0)); d=2*normal.dot(view)*normal-view
        d.rotate(__import__('mathutils').Matrix.Rotation(s.rotation,3,'Z'))
        obj=next((o for o in context.scene.objects if o.type=='LIGHT' and o.get(TAG)),None)
        if obj is None:
            data=bpy.data.lights.new('HDRI Sun','SUN'); data.energy=1; obj=bpy.data.objects.new('HDRI Sun',data); context.collection.objects.link(obj); obj[TAG]=True
        # Sample the bright source in scene-linear RGB; normalize hue without changing energy.
        rad=max(1,round(min(width,height)*.002))
        ys=np.arange(max(0,y*step-rad),min(height,y*step+rad+1))
        xs=np.arange(x*step-rad,x*step+rad+1)%width
        patch=adjusted_rgb(a[ys[:,None],xs[None,:],:3],s)
        pl=patch @ np.array([.2126,.7152,.0722]); mask=pl>=pl.max()*.5
        c=patch[mask].mean(axis=0) if mask.any() else adjusted_rgb(rgb[y,x],s)
        obj.data.color=tuple(float(t) for t in np.clip(c/max(float(c.max()),1e-8),0,1)) if c.max()>1e-8 else (1,1,1)
        obj.rotation_euler=(-d).to_track_quat('-Z','Y').to_euler()
        context.view_layer.update()
        world(s,context)
        return {'FINISHED'}
class Rotate(bpy.types.Operator):
    bl_idname='hdristudio.rotate'; bl_label='Rotate HDRI'; bl_options={'REGISTER','UNDO'}
    def invoke(self,context,event):
        self.start=context.scene.hdri_studio.rotation; self.x=event.mouse_x; context.window_manager.modal_handler_add(self); return {'RUNNING_MODAL'}
    def modal(self,context,event):
        s=context.scene.hdri_studio
        if event.type=='MOUSEMOVE': s.rotation=self.start+(event.mouse_x-self.x)*.008
        elif event.type in {'ESC','RIGHTMOUSE'}: s.rotation=self.start; return {'CANCELLED'}
        elif event.type in {'LEFTMOUSE','RET','NUMPAD_ENTER'}: return {'FINISHED'}
        return {'RUNNING_MODAL'}
class Panel(bpy.types.Panel):
    bl_label='HDRI Studio'; bl_idname='VIEW3D_PT_hdri_studio'; bl_space_type='VIEW_3D'; bl_region_type='UI'; bl_category='HDRI Studio'
    def draw(self,context):
        s=context.scene.hdri_studio; l=self.layout
        l.prop(s,'folder'); l.prop(s,'recursive'); r=l.row(align=True); r.operator('hdristudio.scan'); r.operator('hdristudio.favorite',text='',icon='ADD').action='ADD'
        for i,f in enumerate(prefs().favorites):
            r=l.row(align=True); o=r.operator('hdristudio.favorite',text=os.path.basename(os.path.normpath(f.path)) or f.path); o.action='OPEN'; o.index=i; o=r.operator('hdristudio.favorite',text='',icon='X'); o.action='REMOVE'; o.index=i
        if entries(s,context):
            l.template_icon_view(s,'choice',show_labels=True,scale=6); r=l.row(align=True)
            for mode,label in [('PREV','Previous'),('NEXT','Next'),('RANDOM','Random')]: r.operator('hdristudio.cycle',text=label).mode=mode
        b=l.box(); b.label(text='Environment Lighting');
        for p in ['projection','rotation','strength','gamma','saturation','tint']: b.prop(s,p)
        b.operator('hdristudio.rotate',text='Rotate (Alt Shift R)'); b.prop(s,'use_sun')
        if s.use_sun: b.operator('hdristudio.sun')
        b=l.box(); b.label(text='Camera Background'); b.prop(s,'background_mode'); b.prop(s,'background_strength')
        if s.background_mode=='COLOR': b.prop(s,'background_color')
        else:
            if s.background_mode=='IMAGE': b.prop(s,'background_path')
            b.prop(s,'ground')
            if s.ground:
                b.prop(s,'ground_height'); b.prop(s,'ground_radius'); b.prop(s,'ground_level')
                b.prop(s,'ground_bevel'); b.prop(s,'ground_auto_color'); b.prop(s,'ground_gain'); b.prop(s,'ground_preserve_sky')
                if context.scene.render.engine != 'CYCLES': b.label(text='Ground requires Cycles',icon='INFO')
                if s.ground_radius <= s.ground_height: b.label(text='Radius must exceed height',icon='INFO')
        l.prop(s,'auto_cleanup'); l.operator('hdristudio.cleanup')
_engine_state = {}
_ground_syncing = False
@bpy.app.handlers.persistent
def ground_engine_changed(scene, depsgraph=None):
    global _ground_syncing
    if _ground_syncing or not hasattr(scene,'hdri_studio'):
        return
    key=scene.as_pointer(); engine=scene.render.engine
    if _engine_state.get(key)==engine:
        return
    _engine_state[key]=engine
    settings=scene.hdri_studio
    sync_sun_visibility(settings,scene)
    w=scene.world
    if not w or not w.get(TAG) or not w.use_nodes:
        remove_ground(scene); return
    e=w.node_tree.nodes.get('HDRI Background')
    _ground_syncing=True
    try: sync_ground(settings,scene,e.image if e else None)
    finally: _ground_syncing=False

@bpy.app.handlers.persistent
def restore_hdri_only(dummy):
    _engine_state.clear()
    for scene in bpy.data.scenes:
        ground_engine_changed(scene)

classes=(Favorite,Preferences,Settings,Scan,Cycle,Fav,Cleanup,Sun,Rotate,Panel)
def register():
    for c in classes: bpy.utils.register_class(c)
    bpy.types.Scene.hdri_studio=PointerProperty(type=Settings)
    bpy.app.handlers.depsgraph_update_post.append(ground_engine_changed)
    bpy.app.handlers.load_post.append(restore_hdri_only)
    kc=bpy.context.window_manager.keyconfigs.addon
    if kc:
        km=kc.keymaps.new(name='3D View',space_type='VIEW_3D'); k=km.keymap_items.new('hdristudio.rotate','R','PRESS',alt=True,shift=True); _keys.append((km,k))
def unregister():
    if restore_hdri_only in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(restore_hdri_only)
    if ground_engine_changed in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(ground_engine_changed)
    _engine_state.clear()
    for scene in bpy.data.scenes: remove_ground(scene)
    for km,k in _keys: km.keymap_items.remove(k)
    _keys.clear(); del bpy.types.Scene.hdri_studio
    for c in reversed(classes): bpy.utils.unregister_class(c)
    for pc,items in _history: bpy.utils.previews.remove(pc)
    _history.clear(); _cache.clear()
if __name__=='__main__': register()
