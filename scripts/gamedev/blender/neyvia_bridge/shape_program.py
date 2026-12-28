"""Execute the bounded CL shape vocabulary, without Python eval or external generators."""
import json
import math
import re
import uuid
import hashlib
import bpy

COLLECTION='LAYA shape program'


def material(obj,colour):
    if len(colour)!=3 or any(not 0<=c<=1 for c in colour): raise ValueError('Colour must be normalized RGB')
    linear=[c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4 for c in colour]
    mat=bpy.data.materials.new(obj.name+' source colour'); mat.diffuse_color=(*linear,1); mat.use_nodes=True
    nodes=mat.node_tree.nodes; nodes.clear()
    output=nodes.new('ShaderNodeOutputMaterial'); emission=nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value=(*linear,1); emission.inputs['Strength'].default_value=1
    mat.node_tree.links.new(emission.outputs[0],output.inputs['Surface']); obj.data.materials.append(mat)


def extrude(args):
    curve=bpy.data.curves.new(args['name'],'CURVE'); curve.dimensions='2D'; curve.resolution_u=1
    curve.fill_mode='BOTH'; curve.extrude=float(args['depth'])/2
    for loop in args['loops']:
        if len(loop)<3: raise ValueError('An outline loop requires three points')
        spline=curve.splines.new('POLY'); spline.points.add(len(loop)-1)
        for point,(x,z) in zip(spline.points,loop): point.co=(x,z,0,1)
        spline.use_cyclic_u=True
    obj=bpy.data.objects.new(args['name'],curve); bpy.context.collection.objects.link(obj)
    obj.rotation_euler=(0,0,0) if args.get('view')=='top' else (math.pi/2,0,{'side':math.pi/2,'back':math.pi}.get(args.get('view'),0))
    bpy.context.view_layer.objects.active=obj; obj.select_set(True)
    bpy.ops.object.convert(target='MESH'); obj=bpy.context.object
    bpy.ops.object.transform_apply(location=False,rotation=True,scale=True)
    return obj


def section_ring(rx,ry,n,sides):
    """Superellipse |x/rx|^n+|y/ry|^n=1 sampled at `sides` points evenly by arc length (local 2D)."""
    e=2./n; fine=sides*4; ring=[]
    for i in range(fine):
        c,s=math.cos(i*2*math.pi/fine),math.sin(i*2*math.pi/fine)
        ring.append((rx*math.copysign(abs(c)**e,c),ry*math.copysign(abs(s)**e,s)))
    lengths=[0.]
    for i in range(fine): lengths.append(lengths[-1]+math.dist(ring[i],ring[(i+1)%fine]))
    out=[]; j=0
    for i in range(sides):
        at=lengths[-1]*i/sides
        while lengths[j+1]<at: j+=1
        f=(at-lengths[j])/max(lengths[j+1]-lengths[j],1e-12); a,b=ring[j],ring[(j+1)%fine]
        out.append((a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1])))
    return out


def prism(args):
    """A drawn outline pushed along its camera's line of sight: loop = [[x,y,z],...] (the outline in the plane through
    the origin, in order), axis = the line of sight, depth = how far each way. The exact silhouette cone of an
    orthographic view; two of them intersected make a box-like prop with flat faces and sharp corners."""
    loop=[tuple(float(c) for c in q) for q in args['loop']]; axis=[float(c) for c in args['axis']]; depth=float(args.get('depth',4.))
    if not 3<=len(loop)<=4096 or not 0<depth<=100: raise ValueError('Prism exceeds limits')
    al=math.sqrt(sum(c*c for c in axis))
    if not al>1e-9 or not all(math.isfinite(c) for q in loop for c in q): raise ValueError('Invalid prism')
    axis=[c/al for c in axis]; n=len(loop)
    vertices=[tuple(q[i]-axis[i]*depth for i in range(3)) for q in loop]+[tuple(q[i]+axis[i]*depth for i in range(3)) for q in loop]
    faces=[tuple(range(n)),tuple(reversed(range(n,2*n)))]+[(i,(i+1)%n,n+(i+1)%n,n+i) for i in range(n)]
    mesh=bpy.data.meshes.new(args['name']); mesh.from_pydata(vertices,[],faces); mesh.update()
    import bmesh
    bm=bmesh.new(); bm.from_mesh(mesh); bmesh.ops.recalc_face_normals(bm,faces=bm.faces); bm.to_mesh(mesh); bm.free()
    obj=bpy.data.objects.new(args['name'],mesh); bpy.context.collection.objects.link(obj); return obj


def smooth_by_angle(obj,degrees):
    """Curved runs (an arch) shade smooth, folds sharper than `degrees` stay crisp."""
    import bmesh
    bm=bmesh.new(); bm.from_mesh(obj.data); limit=math.radians(degrees)
    for edge in bm.edges:
        edge.smooth=not (edge.is_manifold and edge.calc_face_angle(0.)>limit)
    for face in bm.faces: face.smooth=True
    bm.to_mesh(obj.data); bm.free()


def tube(args):
    """A part swept along a curved spine: a crossguard, a handle, a spout. spine = [[x,y,z],...]; sections =
    [[rx, ry(, roundness)]] per spine point (or one for all). Each section lies across the spine: its first axis
    in the plane the spine bends in, its second along world Y (depth) projected off the tangent, so a spine drawn
    in the front view keeps a fixed, untwisted depth axis. Ends are capped."""
    spine=args['spine']; sides=int(args.get('sides',24)); sections=args['sections']
    if not 2<=len(spine)<=256 or not 3<=sides<=128: raise ValueError('Tube resolution exceeds limits')
    if len(sections)==1: sections=sections*len(spine)
    if len(sections)!=len(spine): raise ValueError('A tube needs one section or one per spine point')
    pts=[tuple(float(c) for c in p) for p in spine]
    if not all(math.isfinite(c) for p in pts for c in p): raise ValueError('Invalid tube spine')
    vertices=[]
    for k,(p,sec) in enumerate(zip(pts,sections)):
        a,b=pts[max(k-1,0)],pts[min(k+1,len(pts)-1)]
        t=[b[i]-a[i] for i in range(3)]; tl=math.sqrt(sum(c*c for c in t)) or 1.; t=[c/tl for c in t]
        side=[0.,1.,0.]; d=sum(side[i]*t[i] for i in range(3)); side=[side[i]-d*t[i] for i in range(3)]
        sl=math.sqrt(sum(c*c for c in side))
        if sl<1e-6: side=[1.,0.,0.]; d=t[0]; side=[side[i]-d*t[i] for i in range(3)]; sl=math.sqrt(sum(c*c for c in side))
        side=[c/sl for c in side]
        normal=[t[1]*side[2]-t[2]*side[1],t[2]*side[0]-t[0]*side[2],t[0]*side[1]-t[1]*side[0]]
        rx,ry=float(sec[0]),float(sec[1]); n=float(sec[2]) if len(sec)>2 else 2.
        if not (rx>0 and ry>0 and .5<=n<=24): raise ValueError('Invalid tube section')
        for u,v in section_ring(rx,ry,n,sides):
            vertices.append(tuple(p[i]+u*normal[i]+v*side[i] for i in range(3)))
    faces=[tuple(reversed(range(sides)))]
    for j in range(len(pts)-1):
        for i in range(sides):
            nxt=(i+1)%sides; faces.append((j*sides+i,j*sides+nxt,(j+1)*sides+nxt,(j+1)*sides+i))
    faces.append(tuple((len(pts)-1)*sides+i for i in range(sides)))
    mesh=bpy.data.meshes.new(args['name']); mesh.from_pydata(vertices,[],faces); mesh.update()
    obj=bpy.data.objects.new(args['name'],mesh); bpy.context.collection.objects.link(obj); return obj


def sweep(args):
    # Sections = [z, center_x, center_y, radius_x, radius_y(, roundness)]. A lathe is the
    # same native construction with equal radii; endpoints are capped. Roundness is the
    # superellipse exponent |x/rx|^n+|y/ry|^n=1: 2 an ellipse, below 2 toward a diamond (a
    # blade's edge), above 2 toward a rounded rectangle (a chest's body).
    sections=args['sections']; sides=int(args.get('sides',32))
    if not 3<=sides<=256 or not 2<=len(sections)<=512: raise ValueError('Sweep resolution exceeds limits')
    vertices=[]
    for section in sections:
        if len(section) not in (5,6): raise ValueError('A sweep section is [z, x, y, rx, ry] or [z, x, y, rx, ry, roundness]')
        z,cx,cy,rx,ry=(float(v) for v in section[:5]); n=float(section[5]) if len(section)==6 else 2.
        if not all(math.isfinite(v) for v in (z,cx,cy,rx,ry,n)) or rx<0 or ry<0 or not .5<=n<=24: raise ValueError('Invalid sweep section')
        e=2./n; fine=sides*4; ring=[]
        for i in range(fine):
            c,s=math.cos(i*2*math.pi/fine),math.sin(i*2*math.pi/fine)
            ring.append((cx+rx*math.copysign(abs(c)**e,c),cy+ry*math.copysign(abs(s)**e,s)))
        # even spacing by arc length: a boxy section sampled by angle bunches its vertices in the corners
        lengths=[0.]
        for i in range(fine): lengths.append(lengths[-1]+math.dist(ring[i],ring[(i+1)%fine]))
        j=0
        for i in range(sides):
            at=lengths[-1]*i/sides
            while lengths[j+1]<at: j+=1
            f=(at-lengths[j])/max(lengths[j+1]-lengths[j],1e-12); a,b=ring[j],ring[(j+1)%fine]
            vertices.append((a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1]),z))
    faces=[tuple(reversed(range(sides)))]
    for j in range(len(sections)-1):
        for i in range(sides):
            nxt=(i+1)%sides; faces.append((j*sides+i,j*sides+nxt,(j+1)*sides+nxt,(j+1)*sides+i))
    hollow=args.get('hollow')
    if hollow:
        # an open top (a mug, a bowl, a bucket): the rim turns inward, an inner wall `wall` thick runs down `depth`
        # following the outer sections, and a floor closes it
        wall=float(hollow.get('wall',.05)); top=float(sections[-1][0]); depth=float(hollow.get('depth',(top-float(sections[0][0]))*.85))
        inner=[k for k in range(len(sections)) if float(sections[k][0])>=top-depth] or [len(sections)-1]
        inner=inner[::-1]; base=len(vertices); last=len(sections)-1
        for r,k in enumerate(inner):
            for i in range(sides):
                x,y,z=vertices[k*sides+i]; cx,cy=float(sections[k][1]),float(sections[k][2])
                dx,dy=x-cx,y-cy; dl=math.hypot(dx,dy) or 1.; shrink=max(dl-wall,dl*.2)/dl
                vertices.append((cx+dx*shrink,cy+dy*shrink,z if r else top))
        for i in range(sides):  # rim: outer top ring to inner top ring
            nxt=(i+1)%sides; faces.append((last*sides+i,last*sides+nxt,base+nxt,base+i))
        for r in range(len(inner)-1):
            for i in range(sides):
                nxt=(i+1)%sides; a0,b0=base+r*sides,base+(r+1)*sides
                faces.append((a0+i,a0+nxt,b0+nxt,b0+i))
        faces.append(tuple(base+(len(inner)-1)*sides+i for i in reversed(range(sides))))
    else:
        faces.append(tuple((len(sections)-1)*sides+i for i in range(sides)))
    mesh=bpy.data.meshes.new(args['name']); mesh.from_pydata(vertices,[],faces); mesh.update()
    obj=bpy.data.objects.new(args['name'],mesh); bpy.context.collection.objects.link(obj); return obj


def project_views(obj,args,project_path):
    """Per-face source-view colour from the fitted cameras (occlusion is not modelled)."""
    import numpy as np
    from .hull_math import project,rotation,FRAME
    mesh=obj.data
    uv=mesh.uv_layers.new(name='SourceView') if not mesh.uv_layers else mesh.uv_layers.active
    views=args['views']
    if not 1<=len(views)<=12: raise ValueError('Texture projection needs one to twelve fitted views')
    base=mesh.materials[0] if mesh.materials else None
    slots=[]; toward=[]
    for view in views:
        image=bpy.data.images.load(str(project_path(view['path'])),check_existing=True)
        image.colorspace_settings.name='sRGB'
        mat=base.copy() if base else bpy.data.materials.new('LAYA view'); mat.name=obj.name+' '+view['view']
        mesh.materials.append(mat); slots.append(len(mesh.materials)-1)
        texture=mat.node_tree.nodes.new('ShaderNodeTexImage'); texture.image=image; texture.interpolation='Linear'
        emission=next(n for n in mat.node_tree.nodes if n.type=='EMISSION')
        mat.node_tree.links.new(texture.outputs['Color'],emission.inputs['Color'])
        mat.node_tree.nodes.active=texture
        toward.append(rotation(view['camera'])[2])
    toward=np.asarray(toward)
    count=len(mesh.polygons)
    normals=np.zeros(count*3); mesh.polygons.foreach_get('normal',normals); normals=normals.reshape(-1,3)
    matrix=np.asarray(obj.matrix_world.to_3x3()); normals=normals@matrix.T
    loops=np.zeros(len(mesh.loops),np.int32); mesh.loops.foreach_get('vertex_index',loops)
    starts=np.zeros(count,np.int32); totals=np.zeros(count,np.int32)
    mesh.polygons.foreach_get('loop_start',starts); mesh.polygons.foreach_get('loop_total',totals)
    order=np.concatenate([np.arange(s,s+t) for s,t in zip(starts,totals)]) if count else np.zeros(0,int)
    owner=np.empty(len(mesh.loops),np.int32); owner[order]=np.repeat(np.arange(count),totals)
    facing=normals@toward.T
    # Earlier views are the more trusted readings (anchor first): small priority margin.
    score=facing-.04*np.arange(len(views))[None,:]  # a near tie only: the view that faces the surface wins
    passes=max(0,min(8,int(args.get('seamPasses',0))))
    if passes and count:
        # Seams: neighbouring faces vote, so the view choice changes along clean borders instead of speckling.
        edges=np.zeros(len(mesh.loops),np.int32); mesh.loops.foreach_get('edge_index',edges)
        by_edge=np.argsort(edges,kind='stable'); e=edges[by_edge]; f=owner[by_edge]
        same=e[1:]==e[:-1]; a,b=f[:-1][same],f[1:][same]
        for _ in range(passes):
            total=score.copy(); n=np.ones(count)
            np.add.at(total,a,score[b]); np.add.at(total,b,score[a]); np.add.at(n,a,1); np.add.at(n,b,1)
            score=total/n[:,None]
        score=np.where(facing>.05,score,-9)  # never a view that sees the face from behind
    choice=np.argmax(score,axis=1)
    mesh.polygons.foreach_set('material_index',np.asarray(slots)[choice].astype(np.int32))
    coords=np.zeros(len(mesh.vertices)*3); mesh.vertices.foreach_get('co',coords)
    world=coords.reshape(-1,3)@matrix.T+np.asarray(obj.matrix_world.translation)
    result=np.zeros((len(mesh.loops),2))
    for index,view in enumerate(views):
        selected=choice[owner]==index
        u,v,_=project(world[loops[selected]],view['camera'])
        result[selected]=np.stack([u/FRAME,1-v/FRAME],1)
    uv.data.foreach_set('uv',result.astype(np.float32).ravel())


def view_visibility(obj,views):
    """One 0/1 point attribute per view: 1 where the vertex, nudged off the surface along its normal, has a clear line
    toward that view's (orthographic) camera."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from .hull_math import rotation
    mesh=obj.data; world=obj.matrix_world; normal_world=world.to_3x3().inverted().transposed()
    points=[world@v.co for v in mesh.vertices]; normals=[(normal_world@v.normal).normalized() for v in mesh.vertices]
    tree=BVHTree.FromPolygons(points,[tuple(f.vertices) for f in mesh.polygons],epsilon=0.)
    low=[min(p[i] for p in points) for i in range(3)]; high=[max(p[i] for p in points) for i in range(3)]
    nudge=1e-3*max(h-l for h,l in zip(high,low))
    names=[]
    for index,view in enumerate(views):
        toward=Vector(tuple(float(c) for c in rotation(view['camera'])[2])).normalized()
        name=f'laya_seen_{index}'
        layer=mesh.attributes.get(name) or mesh.attributes.new(name,'FLOAT','POINT')
        values=[0.]*len(points)
        for i,(point,normal) in enumerate(zip(points,normals)):
            if normal.dot(toward)<-.2: continue  # faces away: the facing weight already drops it
            hit=tree.ray_cast(point+normal*nudge+toward*nudge,toward)
            values[i]=0. if hit[0] is not None else 1.
        layer.data.foreach_set('value',values)
        names.append(name)
    return names


def bake_views(obj,args,project_path):
    """Game-ready texture: one UV atlas baked from every fitted view, each weighted by how squarely it faces the
    surface (exp(sharpness*(facing-1))), so seams blend instead of switching per face and a surface no view faces
    (under a ledge) still takes its nearest views. A view only paints what it sees: each vertex casts a ray toward
    every view's camera (a BVH of the mesh) and a hit hides it from that view, so a chest's end band is not painted on
    its back. A point no view sees keeps the facing blend."""
    from pathlib import Path
    from .hull_math import rotation,FRAME
    views=args['views']
    if not 1<=len(views)<=12: raise ValueError('Texture bake needs one to twelve fitted views')
    size=max(256,min(4096,int(args.get('size',2048)))); sharpness=max(1.,min(64.,float(args.get('sharpness',24))))
    mesh=obj.data
    for layer in list(mesh.uv_layers): mesh.uv_layers.remove(layer)
    mesh.uv_layers.new(name='Atlas')
    bpy.ops.object.select_all(action='DESELECT'); obj.select_set(True); bpy.context.view_layer.objects.active=obj
    bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT')
    try: bpy.ops.uv.smart_project(angle_limit=math.radians(66),island_margin=.002)
    finally: bpy.ops.object.mode_set(mode='OBJECT')
    visibility=view_visibility(obj,views)
    mat=bpy.data.materials.new(obj.name+' baked'); mat.use_nodes=True
    nodes=mat.node_tree.nodes; links=mat.node_tree.links; nodes.clear()
    output=nodes.new('ShaderNodeOutputMaterial'); emission=nodes.new('ShaderNodeEmission')
    links.new(emission.outputs[0],output.inputs['Surface'])
    geometry=nodes.new('ShaderNodeNewGeometry')
    def node(kind,operation,*inputs):
        n=nodes.new(kind); n.operation=operation
        for i,x in enumerate(inputs):
            if kind=='ShaderNodeVectorMath' and operation=='SCALE' and i==1: i='Scale'  # the factor socket, not a vector
            if isinstance(x,(int,float)): n.inputs[i].default_value=x
            elif isinstance(x,(tuple,list)): n.inputs[i].default_value=tuple(float(c) for c in x)
            else: links.new(x,n.inputs[i])
        return n.outputs['Value'] if kind=='ShaderNodeVectorMath' and operation=='DOT_PRODUCT' else n.outputs[0]
    colour=None
    weight_sum=None
    for index,view in enumerate(views):
        image=bpy.data.images.load(str(project_path(view['path'])),check_existing=True); image.colorspace_settings.name='sRGB'
        r=rotation(view['camera']); s=float(view['camera']['scale']); du,dv=view['camera'].get('offset',(0,0))
        x=node('ShaderNodeVectorMath','DOT_PRODUCT',geometry.outputs['Position'],tuple(r[0]))
        y=node('ShaderNodeVectorMath','DOT_PRODUCT',geometry.outputs['Position'],tuple(r[1]))
        u=node('ShaderNodeMath','MULTIPLY_ADD',x,s/FRAME,.5+du/FRAME)
        v=node('ShaderNodeMath','MULTIPLY_ADD',y,s/FRAME,.5-dv/FRAME)
        combine=nodes.new('ShaderNodeCombineXYZ'); links.new(u,combine.inputs[0]); links.new(v,combine.inputs[1])
        texture=nodes.new('ShaderNodeTexImage'); texture.image=image; texture.interpolation='Linear'; texture.extension='EXTEND'
        links.new(combine.outputs[0],texture.inputs['Vector'])
        facing=node('ShaderNodeVectorMath','DOT_PRODUCT',geometry.outputs['Normal'],tuple(r[2]))
        weight=node('ShaderNodeMath','EXPONENT',node('ShaderNodeMath','MULTIPLY_ADD',facing,sharpness,-sharpness))
        seen=nodes.new('ShaderNodeAttribute'); seen.attribute_name=visibility[index]
        # hidden points keep a thousandth of their weight: where no view sees the surface, the facing blend remains
        weight=node('ShaderNodeMath','MULTIPLY',weight,node('ShaderNodeMath','MULTIPLY_ADD',seen.outputs['Fac'],.999,.001))
        trust=max(0.,min(1.,float(view.get('trust',1.))))  # a drawing that disagrees with the solved outline counts less
        if trust<1: weight=node('ShaderNodeMath','MULTIPLY',weight,max(trust,1e-6))
        part=node('ShaderNodeVectorMath','SCALE',texture.outputs['Color'],weight)
        colour=part if colour is None else node('ShaderNodeVectorMath','ADD',colour,part)
        weight_sum=weight if weight_sum is None else node('ShaderNodeMath','ADD',weight_sum,weight)
    total=node('ShaderNodeMath','ADD',weight_sum,1e-9)
    links.new(node('ShaderNodeVectorMath','SCALE',colour,node('ShaderNodeMath','DIVIDE',1.,total)),emission.inputs['Color'])
    atlas=bpy.data.images.new(obj.name+' atlas',size,size,alpha=False)
    target=nodes.new('ShaderNodeTexImage'); target.image=atlas; nodes.active=target
    mesh.materials.clear(); mesh.materials.append(mat)
    scene=bpy.context.scene; engine=scene.render.engine
    scene.render.engine='CYCLES'; scene.cycles.samples=1; scene.cycles.device='CPU'
    try: bpy.ops.object.bake(type='EMIT',margin=8,use_clear=True)
    finally: scene.render.engine=engine
    path=Path(project_path(views[0]['path'])).parent/(obj.name+'-atlas.png')
    atlas.filepath_raw=str(path); atlas.file_format='PNG'; atlas.save()
    nodes.clear()
    output=nodes.new('ShaderNodeOutputMaterial'); emission=nodes.new('ShaderNodeEmission'); links.new(emission.outputs[0],output.inputs['Surface'])
    texture=nodes.new('ShaderNodeTexImage'); texture.image=atlas; texture.interpolation='Linear'
    links.new(texture.outputs['Color'],emission.inputs['Color']); nodes.active=texture
    return str(path)


def execute(program,project_path):
    if len(program)>500_000: raise ValueError('CL shape program exceeds 500 KB')
    operations=[]
    for line in program.splitlines():
        if not line.strip() or line.startswith(('CL ','L ','--')): continue
        match=re.fullmatch(r'shape\.([a-z_]+)\((\{.*\})\)',line)
        if not match: raise ValueError('Expected a literal shape operation')
        args=json.loads(match[2],parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite number')))
        operations.append((match[1],args))
    if not 1<=len(operations)<=100: raise ValueError('Shape program needs 1..100 operations')
    previous=bpy.data.collections.get(COLLECTION)
    collection=bpy.data.collections.new(COLLECTION+' candidate '+uuid.uuid4().hex)
    bpy.context.scene.collection.children.link(collection)
    try:
        result=build(operations,collection,project_path)
    except Exception:
        for obj in list(collection.objects): bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.collections.remove(collection)
        raise
    if previous:
        for obj in list(previous.objects): bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.collections.remove(previous)
    collection.name=COLLECTION
    collection['laya_program_sha256']=hashlib.sha256(program.encode()).hexdigest()
    return result


def build(operations,collection,project_path):
    created={}
    for operation,args in operations:
        bpy.ops.object.select_all(action='DESELECT')
        if operation in {'extrude','sweep','lathe','primitive','visual_hull','tube','prism'}:
            if args['name'] in created: raise ValueError('Duplicate shape identity')
            if operation=='visual_hull':
                from .visual_hull import build as hull
                obj=hull(args)
            elif operation=='extrude': obj=extrude(args)
            elif operation=='tube': obj=tube(args)
            elif operation=='prism': obj=prism(args)
            elif operation in {'sweep','lathe'}:
                if operation=='lathe': args={**args,'sections':[[z,0,0,r,r] for z,r in args['profile']]}
                obj=sweep(args)
            else:
                primitive=args['kind']
                operators={'box':bpy.ops.mesh.primitive_cube_add,'sphere':bpy.ops.mesh.primitive_uv_sphere_add,
                           'cylinder':bpy.ops.mesh.primitive_cylinder_add,'cone':bpy.ops.mesh.primitive_cone_add}
                if primitive not in operators: raise ValueError('Unknown primitive')
                operators[primitive](); obj=bpy.context.object; obj.name=args['name']
                obj.scale=args.get('scale',[1,1,1]); obj.location=args.get('location',[0,0,0])
            for owner in list(obj.users_collection): owner.objects.unlink(obj)
            collection.objects.link(obj); created[args['name']]=obj; material(obj,args.get('colour',[.5,.5,.5]))
            continue
        obj=created[args['target']]; obj.select_set(True); bpy.context.view_layer.objects.active=obj
        if operation=='join':
            # parts become one mesh (one UV atlas, one draw call); overlapping shells are kept, as game props do
            for name in args['parts']:
                part=created.pop(name); part.select_set(True)
            obj.select_set(True); bpy.context.view_layer.objects.active=obj; bpy.ops.object.join()
            for polygon in obj.data.polygons: polygon.use_smooth=True
            continue
        if operation=='boolean':
            modifier=obj.modifiers.new('CL boolean','BOOLEAN'); modifier.operation=args['operation']; modifier.solver='EXACT'
            modifier.object=created[args['operand']]; bpy.ops.object.modifier_apply(modifier=modifier.name)
            bpy.data.objects.remove(created.pop(args['operand']),do_unlink=True)
            if args.get('detail'):
                # flat subdivision: a carved box is a few large faces, and the bake's per-vertex visibility needs
                # vertices across them; edges and corners stay exactly where they were. Faces over four corners are
                # split into triangles first: simple subdivision fans an n-gon out from its centre, and a concave face
                # (a table's front cut between its legs, an axe's beard) has its centre in the gap, so the fan filled it
                import bmesh
                bm=bmesh.new(); bm.from_mesh(obj.data)
                bmesh.ops.triangulate(bm,faces=[f for f in bm.faces if len(f.verts)>4],quad_method='BEAUTY',ngon_method='BEAUTY')
                bm.to_mesh(obj.data); bm.free(); obj.data.update()
                modifier=obj.modifiers.new('CL detail','SUBSURF'); modifier.subdivision_type='SIMPLE'
                modifier.levels=modifier.render_levels=max(1,min(5,int(args['detail']))); bpy.ops.object.modifier_apply(modifier=modifier.name)
            if args.get('smoothAngle') is not None: smooth_by_angle(obj,float(args['smoothAngle']))
        elif operation in {'bevel','subdivide','mirror','displace'}:
            kind={'bevel':'BEVEL','subdivide':'SUBSURF','mirror':'MIRROR','displace':'DISPLACE'}[operation]
            modifier=obj.modifiers.new('CL '+operation,kind)
            if operation=='bevel': modifier.width=max(0,min(.2,float(args.get('width',.02)))); modifier.segments=2
            elif operation=='subdivide': modifier.levels=min(2,max(1,int(args.get('levels',1))))
            elif operation=='mirror': modifier.use_axis=tuple(i==int(args.get('axis',0)) for i in range(3))
            else:
                image=bpy.data.images.load(str(project_path(args['path'])),check_existing=True)
                texture=bpy.data.textures.new('CL observed depth','IMAGE'); texture.image=image
                modifier.texture=texture; modifier.strength=min(.5,max(0,float(args.get('strength',.1)))); modifier.texture_coords='UV'
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        elif operation=='smooth':
            # Voxel remesh at the hull pitch, then bounded Laplacian relaxation.
            step=float(obj.get('laya_hull_step',.02))
            remesh=obj.modifiers.new('CL remesh','REMESH'); remesh.mode='VOXEL'
            remesh.voxel_size=max(.002,min(.2,step*float(args.get('pitch',.75))))
            bpy.ops.object.modifier_apply(modifier=remesh.name)
            iterations=max(0,min(30,int(args.get('iterations',6))))
            if args.get('preserve'):
                import numpy as np
                # Taubin relaxation: a shrink step then an inflate step, so voxel stairs go without the outline shrinking.
                mesh=obj.data; n=len(mesh.vertices)
                co=np.zeros(n*3); mesh.vertices.foreach_get('co',co); co=co.reshape(-1,3)
                ends=np.zeros(len(mesh.edges)*2,np.int32); mesh.edges.foreach_get('vertices',ends); ends=ends.reshape(-1,2)
                degree=np.zeros(n); np.add.at(degree,ends[:,0],1); np.add.at(degree,ends[:,1],1); degree=np.maximum(degree,1)[:,None]
                lam=max(0.,min(1.,float(args.get('factor',.5))))
                for _ in range(iterations):
                    for weight in (lam,-(lam+.03)):
                        total=np.zeros_like(co); np.add.at(total,ends[:,0],co[ends[:,1]]); np.add.at(total,ends[:,1],co[ends[:,0]])
                        co=co+weight*(total/degree-co)
                mesh.vertices.foreach_set('co',co.ravel()); mesh.update()
            else:
                relax=obj.modifiers.new('CL relax','SMOOTH'); relax.factor=max(0.,min(1.,float(args.get('factor',.5))))
                relax.iterations=iterations
                bpy.ops.object.modifier_apply(modifier=relax.name)
            for polygon in obj.data.polygons: polygon.use_smooth=True
        elif operation=='project_texture':
            project_views(obj,args,project_path)
        elif operation=='bake_texture':
            bake_views(obj,args,project_path)
        else: raise ValueError('Unknown shape operation: '+operation)
    bpy.context.view_layer.update()
    return {'objects':list(created),'operations':len(operations),'vertices':sum(len(o.data.vertices) for o in created.values())}
