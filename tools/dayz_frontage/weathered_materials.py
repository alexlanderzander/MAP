"""Original repeatable, metre-scaled surface materials for the DayZ frontage pilot.

All weathering is an inferred game-art choice. Surface height is generated
independently from discoloration. No reference photograph is used as a texture.
"""
from pathlib import Path
import json

import numpy as np
from PIL import Image


ROOF_COLUMNS = 10
ROOF_COURSES = 10


FLOOR_COLUMNS=4
FLOOR_ROWS=16

BRICK_COLUMNS = 8
BRICK_COURSES = 28


def brick_layout(u, v):
    """Periodic running bond with rounded brick corners in physical metres."""
    row = np.floor(v * BRICK_COURSES).astype(int)
    x = u * BRICK_COLUMNS + (row % 2) * .5
    col = np.floor(x).astype(int)
    y = v * BRICK_COURSES
    dx = np.minimum(x % 1, 1-x % 1) * (2/BRICK_COLUMNS)
    dy = np.minimum(y % 1, 1-y % 1) * (2/BRICK_COURSES)
    # Signed distance inside a rounded cell: straight edges remain unchanged.
    radius = .010
    qx, qy = radius-dx, radius-dy
    distance = radius-(np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
                       + np.minimum(np.maximum(qx, qy), 0))
    return row % BRICK_COURSES, col % BRICK_COLUMNS, distance


def brick_face_weight(distance):
    weight = np.clip((distance-.004)/.004, 0, 1)
    return weight*weight*(3-2*weight)


def brick_relief(distance, medium, fine):
    """Metre-valued recessed, tooled mortar with mineral micro-relief."""
    face = brick_face_weight(distance)
    groove = np.clip(distance/.004, 0, 1)
    groove = groove*groove*(3-2*groove)
    joint_height = -.0038-.0006*(1-groove)+.00025*medium+.00018*fine
    brick_height = .00045*medium+.00034*fine
    return joint_height*(1-face)+brick_height*face


def test_brick_relief():
    d = np.array([-.002, 0., .002, .004, .008, .016])
    np.testing.assert_allclose(brick_relief(d, 0., 0.), [-.0044,-.0044,-.0041,-.0038,0.,0.], atol=1e-12, rtol=0)
    assert brick_relief(0.,1.,1.) < brick_relief(.008,-1.,-1.)
    np.testing.assert_allclose(brick_relief(.008,1.,1.), .00079, atol=1e-12)
    np.testing.assert_allclose(brick_relief(0.,1.,1.)-brick_relief(0.,-1.,-1.),.00086,atol=1e-12)
    # Smooth joint centre, shoulder and full-height transition.
    eps = 1e-7
    for edge in (0., .004, .008):
        left = (brick_relief(edge, .4, -.2)-brick_relief(edge-eps,.4,-.2))/eps
        right = (brick_relief(edge+eps,.4,-.2)-brick_relief(edge,.4,-.2))/eps
        assert abs(left-right) < .001
    u=np.linspace(.003,.997,97)[None,:]; v=np.linspace(.009,.991,93)[:,None]
    _,_,dist=brick_layout(u,v)
    medium=np.sin(2*np.pi*u); fine=np.cos(2*np.pi*v)
    expected=brick_relief(dist,medium,fine)
    for du,dv in ((1,0),(0,1),(-1,-1)):
        _,_,dd=brick_layout(u+du,v+dv)
        np.testing.assert_allclose(brick_relief(dd,medium,fine),expected,atol=1e-12,rtol=0)
    print('Brick relief: recess, grit, smooth transitions and tile periodicity passed')


def test_brick_layout():
    u = np.linspace(.003, .997, 97)[None, :]
    v = np.linspace(.009, .991, 93)[:, None]
    row, col, distance = brick_layout(u, v)
    for du, dv in ((1, 0), (0, 1), (-1, -1)):
        rr, cc, dd = brick_layout(u+du, v+dv)
        np.testing.assert_array_equal(rr, row)
        np.testing.assert_array_equal(cc, col)
        np.testing.assert_allclose(dd, distance, atol=1e-12, rtol=0)
    # Half-brick shift between neighbouring courses.
    for r in range(-1, BRICK_COURSES+1):
        _, _, d = brick_layout(np.array([0., .0625]), (r+.5)/BRICK_COURSES)
        np.testing.assert_allclose(d, [0., 1/BRICK_COURSES] if r%2==0 else [1/BRICK_COURSES, 0.], atol=1e-12)
    # The straight mortar profile is unchanged: 4 mm flat, 8 mm full brick.
    _, _, straight = brick_layout(np.array([.002,.003,.004]), .5/BRICK_COURSES)
    np.testing.assert_allclose(brick_face_weight(straight), [0., .5, 1.], atol=1e-12)
    # A corner is rounded rather than the old square min(dx,dy) profile.
    _, _, corner = brick_layout(.003, .003)
    assert 0 < brick_face_weight(corner) < brick_face_weight(straight[1])
    _, _, center = brick_layout(.0625, .5/BRICK_COURSES)
    assert brick_face_weight(center) == 1
    print('Brick layout regression: periodic bond, mortar profile and rounded corners passed')


def floor_plank_layout(u, v):
    """Return periodic plank indices and physical distance (metres) to a joint."""
    row = np.floor(v * FLOOR_ROWS).astype(int)
    x = u * FLOOR_COLUMNS + (row % 2) * .5
    col = np.floor(x).astype(int)
    xphase = x % 1
    yphase = (v * FLOOR_ROWS) % 1
    seam = np.minimum(np.minimum(xphase, 1-xphase) * (2/FLOOR_COLUMNS),
                      np.minimum(yphase, 1-yphase) * (2/FLOOR_ROWS))
    return row % FLOOR_ROWS, col % FLOOR_COLUMNS, seam



def floor_plank_grain(u, v, rng):
    """Independent longitudinal grain for each plank in the repeating tile."""
    row = np.floor(v * FLOOR_ROWS).astype(int)
    x = u * FLOOR_COLUMNS + (row % 2) * .5
    col = np.floor(x).astype(int)
    # Two intervals along the 500 mm board and twelve across its 125 mm width.
    # Each board owns its lattice, so fibres cannot continue across end joints.
    lattice = rng.uniform(-1, 1, (FLOOR_ROWS, FLOOR_COLUMNS, 13, 3))
    px = (x % 1) * 2
    py = ((v * FLOOR_ROWS) % 1) * 12
    ix = np.minimum(np.floor(px).astype(int), 1)
    iy = np.minimum(np.floor(py).astype(int), 11)
    fx, fy = px - ix, py - iy
    fx, fy = fx*fx*(3-2*fx), fy*fy*(3-2*fy)
    r, c = row % FLOOR_ROWS, col % FLOOR_COLUMNS
    a = lattice[r,c,iy,ix]
    b = lattice[r,c,iy,ix+1]
    d = lattice[r,c,iy+1,ix]
    e = lattice[r,c,iy+1,ix+1]
    return (a*(1-fx)+b*fx)*(1-fy)+(d*(1-fx)+e*fx)*fy


def floor_plank_roughness(joint, wear, grain):
    """Fade independent plank grain into the shared joint's roughness."""
    return .76+.13*wear+.08*(1-joint)+.025*joint*grain


def test_floor_plank_roughness():
    # Opposite grain values on either side of a joint must not cause
    # a specular/gloss discontinuity in the exported SMDI.
    seam = np.array([0., .001, .002, .004])
    joint = np.clip(seam/.004, 0, 1)
    joint = joint*joint*(3-2*joint)
    wear = .25
    a = floor_plank_roughness(joint, wear, 1.)
    b = floor_plank_roughness(joint, wear, -1.)
    np.testing.assert_allclose(a-b, .05*joint, atol=1e-12, rtol=0)
    np.testing.assert_allclose(a[0], b[0], atol=1e-12, rtol=0)
    np.testing.assert_allclose(a[-1], .76+.13*wear+.025, atol=1e-12, rtol=0)
    np.testing.assert_allclose(b[-1], .76+.13*wear-.025, atol=1e-12, rtol=0)
    print('Parquet roughness regression: continuous joints and independent plank finish passed')


def test_floor_plank_grain():
    u = np.linspace(.013, .987, 93)[None,:]
    v = np.linspace(.017, .983, 91)[:,None]
    sample = lambda x,y: floor_plank_grain(x,y,np.random.default_rng(42))
    grain = sample(u,v)
    for du,dv in ((1,0),(0,1),(-1,-1)):
        np.testing.assert_allclose(sample(u+du,v+dv),grain,rtol=0,atol=1e-12)
    # Equal local coordinates in successive boards must not share a grain pattern.
    x = np.linspace(.02,.23,15)[None,:]
    y = np.linspace(.004,.058,13)[:,None]
    first, second = sample(x,y), sample(x+.25,y)
    assert np.mean(np.abs(first-second)) > .1
    assert np.max(np.abs(grain)) <= 1.
    print('Parquet grain regression: tile periodicity and independent boards passed')


def test_floor_plank_layout():
    u = np.linspace(.003, .997, 99)[None,:]
    v = np.linspace(.009, .991, 97)[:,None]
    rows, cols, seam = floor_plank_layout(u,v)
    for du,dv in ((1,0),(0,1),(-1,-1)):
        rr,cc,ss = floor_plank_layout(u+du,v+dv)
        np.testing.assert_array_equal(rr,rows)
        np.testing.assert_array_equal(cc,cols)
        np.testing.assert_allclose(ss,seam,atol=1e-12,rtol=0)
    # Adjacent rows stagger the end joints by half a 500 mm plank.
    for row in range(-1,FLOOR_ROWS+1):
        _,_,distance = floor_plank_layout(np.array([0.,.125]),(row+.5)/FLOOR_ROWS)
        np.testing.assert_allclose(distance,[0.,.0625] if row%2==0 else [.0625,0.],atol=1e-12,rtol=0)
    # Physical joint width: surface returns to full height 4 mm from the seam.
    _,_,distance = floor_plank_layout(np.array([0.,.001,.002]),.5/FLOOR_ROWS)
    np.testing.assert_allclose(distance,[0.,.002,.004],atol=1e-12,rtol=0)
    print('Parquet layout regression: periodic indices, stagger, physical seam width passed')


def roof_tile_layout(u, v):
    """Periodic slate IDs and physical distance to the nearest joint."""
    rows = np.floor(v * ROOF_COURSES).astype(int)
    x = u * ROOF_COLUMNS + (rows % 2) * .5
    cols = np.floor(x).astype(int)
    xphase = x % 1
    yphase = (v * ROOF_COURSES) % 1
    seam = np.minimum(np.minimum(xphase, 1-xphase) * (2/ROOF_COLUMNS),
                      np.minimum(yphase, 1-yphase) * (2/ROOF_COURSES))
    return rows % ROOF_COURSES, cols % ROOF_COLUMNS, seam


def roof_seam_distance(u, v):
    """Preserve the metre-scaled staggered joints."""
    return roof_tile_layout(u, v)[2]


def roof_tile_finish(u, v, rng):
    rows, cols, seam = roof_tile_layout(u, v)
    joint = np.clip(seam/.006, 0, 1)
    joint = joint*joint*(3-2*joint)
    tint = rng.uniform(-8, 8, (ROOF_COURSES, ROOF_COLUMNS))[rows, cols]
    relief = rng.uniform(-.0006, .0006, (ROOF_COURSES, ROOF_COLUMNS))[rows, cols]
    return joint, joint*tint, joint*relief


def test_roof_tile_finish():
    sample = lambda x,y: roof_tile_finish(x,y,np.random.default_rng(42))
    u = np.linspace(.003,.997,97)[None,:]
    v = np.linspace(.009,.991,93)[:,None]
    reference = sample(u,v)
    for du,dv in ((1,0),(0,1),(-1,-1)):
        for actual, expected in zip(sample(u+du,v+dv),reference):
            np.testing.assert_allclose(actual,expected,atol=1e-12,rtol=0)
    # Tile centres have independent tones and thickness, and both fade at joints.
    _,tint,relief = sample(np.arange(10)/10+.05,.05)
    assert np.ptp(tint)>7 and np.ptp(relief)>.0005
    assert np.max(np.abs(reference[1]))<=8.
    for a in sample(np.arange(10)/10,.05):
        np.testing.assert_allclose(a,0,atol=1e-12,rtol=0)
    assert np.max(np.abs(reference[2]))<=.0006
    print('Roof tile finish: periodic IDs, independent tones, joint blending passed')



def roof_slate_grain(u, v, joint, rng):
    """Independent, directional mineral grain per slate, smoothly faded at joints.

    The 200 mm slate keeps its dimensions; the 2 m UV repeat is unchanged.
    """
    rows, cols, _ = roof_tile_layout(u, v)
    x = u * ROOF_COLUMNS + (rows % 2) * .5
    # More variation across the slate than along its slope.
    lattice = rng.uniform(-1, 1, (ROOF_COURSES, ROOF_COLUMNS, 4, 9))
    px = (x % 1) * 8
    py = ((v * ROOF_COURSES) % 1) * 3
    ix = np.minimum(np.floor(px).astype(int), 7)
    iy = np.minimum(np.floor(py).astype(int), 2)
    fx, fy = px-ix, py-iy
    fx, fy = fx*fx*(3-2*fx), fy*fy*(3-2*fy)
    a = lattice[rows,cols,iy,ix]
    b = lattice[rows,cols,iy,ix+1]
    d = lattice[rows,cols,iy+1,ix]
    e = lattice[rows,cols,iy+1,ix+1]
    return joint*((a*(1-fx)+b*fx)*(1-fy)+(d*(1-fx)+e*fx)*fy)


def test_roof_slate_grain():
    def sample(u,v):
        joint = roof_tile_finish(u,v,np.random.default_rng(42))[0]
        return roof_slate_grain(u,v,joint,np.random.default_rng(19))
    u=np.linspace(.003,.997,97)[None,:]; v=np.linspace(.009,.991,93)[:,None]
    expected=sample(u,v)
    for du,dv in ((1,0),(0,1),(-1,-1)):
        np.testing.assert_allclose(sample(u+du,v+dv),expected,atol=1e-12,rtol=0)
    x=np.linspace(.012,.088,19)[None,:]; y=np.linspace(.012,.088,17)[:,None]
    assert np.mean(np.abs(sample(x,y)-sample(x+.1,y))) > .1
    np.testing.assert_allclose(sample(np.arange(10)/10,.05),0,atol=1e-12)
    np.testing.assert_allclose(sample(u,0.),0,atol=1e-12)
    assert np.max(np.abs(expected))<=1
    # Grain vanishes quadratically near the joint, avoiding a normal-map ridge.
    assert abs(sample(.000001,.05)) < 1e-5
    print('Roof slate grain: independent tiles, bounded relief, faded joints and periodicity passed')


def roof_albedo(base, broad, medium, fine, joint, tile_tint, patch):
    """Suppress conspicuous repeated macro stains, retaining slate-scale detail.

    The native and GLB mapping still repeats every two metres: reducing the
    low-frequency contrast makes that repeat less visible, not nonperiodic.
    """
    color=base+(broad*2+medium*4+fine*2+tile_tint)[...,None]
    color-=((1-joint)*23)[...,None]
    return color*(1-patch[...,None]*.15)+np.array([122,129,103])*patch[...,None]*.15


def test_roof_albedo_macro_contrast():
    base=np.array([79.,74.,72.])
    zeros=np.zeros((2,2))
    ones=np.ones_like(zeros)
    broad=np.array([[-1.,1.],[-1.,1.]])
    medium=np.array([[-1.,-1.],[1.,1.]])
    color=roof_albedo(base,broad,medium,zeros,ones,zeros,zeros)
    # Broad contrast drops from 18 to 4 code values, medium from 14 to 8.
    np.testing.assert_allclose(color[:,1]-color[:,0],4.)
    np.testing.assert_allclose(color[1]-color[0],8.)
    # Do not erase the actual tile joints or independent tile tone.
    joint=roof_albedo(base,zeros,zeros,zeros,zeros,zeros,zeros)
    face=roof_albedo(base,zeros,zeros,zeros,ones,zeros,zeros)
    np.testing.assert_allclose(face-joint,23.)
    tint=roof_albedo(base,zeros,zeros,zeros,ones,broad*12,zeros)
    np.testing.assert_allclose(tint[:,1]-tint[:,0],24.)
    patch=roof_albedo(base,zeros,zeros,zeros,ones,zeros,ones)
    np.testing.assert_allclose(patch[0,0],.85*base+.15*np.array([122,129,103]))
    # The repeated lichen tint contributes only half the previous contrast.
    np.testing.assert_allclose(patch[0,0]-base,.5*(.30*(np.array([122,129,103])-base)))
    print('Roof albedo: reduced macro contrast, preserved seams and individual tile tones passed')


def roof_roughness(joint, patch, medium, fine):
    """Rough recessed joints and local mineral texture, independent of color.

    This is inferred slate-like game art, not measured roof reflectance.
    """
    return .78+.10*patch+.04*medium+.09*(1-joint)+.015*joint*fine


def test_roof_roughness():
    joint=np.array([0., .5, 1.])
    np.testing.assert_allclose(roof_roughness(joint,0.,0.,0.),[.87,.825,.78])
    np.testing.assert_allclose(roof_roughness(joint,0.,0.,1.)-roof_roughness(joint,0.,0.,-1.),.03*joint,atol=1e-12)
    np.testing.assert_allclose(roof_roughness(joint,.4,0.,0.)-roof_roughness(joint,0.,0.,0.),.04)
    u=np.linspace(.003,.997,97)[None,:]; v=np.linspace(.009,.991,93)[:,None]
    sample=lambda x,y: roof_tile_finish(x,y,np.random.default_rng(42))[0]
    medium=np.sin(2*np.pi*u); fine=np.cos(2*np.pi*v)
    expected=roof_roughness(sample(u,v),.25,medium,fine)
    for du,dv in ((1,0),(0,1),(-1,-1)):
        np.testing.assert_allclose(roof_roughness(sample(u+du,v+dv),.25,medium,fine),expected,atol=1e-12,rtol=0)
    assert expected.min() >= .725 and expected.max() <= .98
    print("Roof roughness: recessed joints, fine detail and periodicity passed")


def plaster_albedo(base, broad, medium, fine, runoff, damp, chips):
    """Keep local mineral damage but soften the repeating two-metre stain tile."""
    color=base+(broad*2+medium*3+fine*2)[...,None]
    color-=runoff[...,None]*np.array([12,11,9])+damp[...,None]*np.array([13,11,9])
    return color*(1-chips[...,None]*.7)+np.array([148,143,128])*chips[...,None]*.7


def test_plaster_albedo_macro_contrast():
    base=np.array([186.,178.,161.])
    zeros=np.zeros((2,2))
    ones=np.ones_like(zeros)
    broad=np.array([[-1.,1.],[-1.,1.]])
    medium=np.array([[-1.,-1.],[1.,1.]])
    a=plaster_albedo(base,broad,medium,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(a[:,1]-a[:,0],4.)
    np.testing.assert_allclose(a[1]-a[0],6.)
    clean=plaster_albedo(base,zeros,zeros,zeros,zeros,zeros,zeros)
    fine=plaster_albedo(base,zeros,zeros,ones,zeros,zeros,zeros)
    np.testing.assert_allclose(fine-clean,2.)
    stained=plaster_albedo(base,zeros,zeros,zeros,ones,ones,zeros)
    np.testing.assert_allclose((clean-stained)[0,0],[25,22,18])
    chipped=plaster_albedo(base,zeros,zeros,zeros,zeros,zeros,ones)
    np.testing.assert_allclose(chipped[0,0],.30*base+.70*np.array([148,143,128]))
    print('Plaster albedo: reduced macro stains, preserved mineral detail and chips passed')


def brick_albedo(base, face, brickvar, tone, medium, fine, runoff, damp):
    """Reduce repeated macro stains, preserving brick tint, grain and mortar."""
    brick=base+(brickvar+5*medium+3*fine)[...,None]+tone[...,None]*np.array([6,3,-2])
    joint=np.array([151,149,137])+6*medium[...,None]+3*fine[...,None]
    color=joint*(1-face[...,None])+brick*face[...,None]
    return color-runoff[...,None]*np.array([10,10,8])-damp[...,None]*np.array([12,10,8])


def test_brick_albedo_macro_contrast():
    base=np.array([126.,83.,69.])
    zeros=np.zeros((2,2))
    ones=np.ones_like(zeros)
    gradient=np.array([[-1.,1.],[-1.,1.]])
    sample=lambda face,var,tone,medium,fine,runoff,damp: brick_albedo(
        base,face,var,tone,medium,fine,runoff,damp)
    clean=sample(ones,zeros,zeros,zeros,zeros,zeros,zeros)
    stained=sample(ones,zeros,zeros,zeros,zeros,ones,ones)
    np.testing.assert_allclose((clean-stained)[0,0],[22,20,16])
    # Brick-specific tint and fine grain remain at their original amplitudes.
    tinted=sample(ones,gradient*14,zeros,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(tinted[:,1]-tinted[:,0],28.)
    hue=sample(ones,zeros,gradient,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(hue[0,1]-hue[0,0],[12,6,-4])
    grain=sample(ones,zeros,zeros,zeros,gradient,zeros,zeros)
    np.testing.assert_allclose(grain[:,1]-grain[:,0],6.)
    # Mortar is independent of brick-specific variations.
    joint=sample(zeros,gradient*14,gradient,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(joint,np.broadcast_to([151,149,137],(2,2,3)))
    half=sample(ones*.5,zeros,zeros,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(half,(clean+joint)*.5)
    print('Brick albedo: reduced repeated stains, preserved individual tint, grain and mortar passed')


def stone_albedo(base, broad, medium, fine, vein, runoff, damp):
    """Subtle mineral variation without high-contrast repeating rain bands."""
    color=base+(broad*3+medium*3+fine*3+vein*6)[...,None]
    return color-runoff[...,None]*np.array([12,11,9])-damp[...,None]*np.array([9,8,7])


def test_stone_albedo_macro_contrast():
    zeros=np.zeros((2,2))
    ones=np.ones_like(zeros)
    gradient=np.array([[-1.,1.],[-1.,1.]])
    for base in (np.array([130.,125.,115.]),np.array([195.,187.,170.])):
        clean=stone_albedo(base,zeros,zeros,zeros,zeros,zeros,zeros)
        stained=stone_albedo(base,zeros,zeros,zeros,zeros,ones,ones)
        np.testing.assert_allclose((clean-stained)[0,0],[21,19,16])
        broad=stone_albedo(base,gradient,zeros,zeros,zeros,zeros,zeros)
        np.testing.assert_allclose(broad[:,1]-broad[:,0],6.)
        vein=stone_albedo(base,zeros,zeros,zeros,gradient,zeros,zeros)
        np.testing.assert_allclose(vein[:,1]-vein[:,0],12.)
        fine=stone_albedo(base,zeros,zeros,gradient,zeros,zeros,zeros)
        np.testing.assert_allclose(fine[:,1]-fine[:,0],6.)
    print('Stone and trim albedo: reduced repeated rain bands, preserved mineral veins and fine grain passed')


def glass_finish(base, broad, medium, fine, runoff, damp):
    """Keep local streaks and optical roughness; soften repeating broad tint.

    This is still an opaque inferred glazing surrogate, not a transmission shader.
    The existing roughness and flat normal are preserved for native export.
    """
    dirt=np.clip(runoff*.65+damp*.45,0,1)
    # Broad damp/tint repeats every 2 m. Reduce it independently of the
    # directional runoff, so fine streaks do not vanish with the macro pattern.
    optical_dirt=np.clip(runoff*.65+damp*.20,0,1)
    color=base+(.75*broad+medium)[...,None]-optical_dirt[...,None]*np.array([13,15,12])
    return color,.12+.27*dirt+.01*fine


def test_glass_finish():
    base=np.array([105.,137.,150.])
    zeros=np.zeros((2,2))
    ones=np.ones_like(zeros)
    broad=np.array([[-1.,1.],[-1.,1.]])
    clean,rough=glass_finish(base,zeros,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(clean,np.broadcast_to(base,(2,2,3)))
    np.testing.assert_allclose(rough,.12)
    tint,_=glass_finish(base,broad,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(tint[:,1]-tint[:,0],1.5)
    streak,streak_rough=glass_finish(base,zeros,zeros,zeros,ones,zeros)
    np.testing.assert_allclose((clean-streak)[0,0],.65*np.array([13,15,12]))
    np.testing.assert_allclose(streak_rough,.12+.27*.65)
    damped,damp_rough=glass_finish(base,zeros,zeros,zeros,zeros,ones)
    np.testing.assert_allclose((clean-damped)[0,0],.20*np.array([13,15,12]))
    np.testing.assert_allclose(damp_rough,.12+.27*.45)
    # Retain exact original roughness, including clipping at full dirt.
    _,combined=glass_finish(base,broad,broad,-broad,ones,ones)
    np.testing.assert_allclose(combined,.39-.01*broad)
    detail,_=glass_finish(base,zeros,broad,zeros,zeros,zeros)
    np.testing.assert_allclose(detail[:,1]-detail[:,0],2.)
    print('Glass finish: reduced repeated tint, preserved runoff and optical roughness passed')


def wood_albedo(base, grain, medium, fine, worn):
    """Dark stained timber with less conspicuous repeated bleaching.

    Preserve longitudinal grain and add fine pores, but do not bake exaggerated
    bright streaks into the 2 m repeating albedo. Wear still affects roughness.
    This is inferred game art rather than a measured finish.
    """
    color=base+(grain*10+medium*2+fine*2)[...,None]
    return color*(1-worn[...,None]*.18)+np.array([125,110,92])*worn[...,None]*.18


def test_wood_albedo():
    base=np.array([70.,36.,29.])
    zeros=np.zeros((2,2))
    ones=np.ones_like(zeros)
    gradient=np.array([[-1.,1.],[-1.,1.]])
    clean=wood_albedo(base,zeros,zeros,zeros,zeros)
    np.testing.assert_allclose(clean,np.broadcast_to(base,(2,2,3)))
    worn=wood_albedo(base,zeros,zeros,zeros,ones)
    np.testing.assert_allclose(worn[0,0],.82*base+.18*np.array([125,110,92]))
    # Preserve directional grain while limiting bleaching to less than half
    # its previous strength; retain a separate high-frequency pore signal.
    grain=wood_albedo(base,gradient,zeros,zeros,zeros)
    np.testing.assert_allclose(grain[:,1]-grain[:,0],20.)
    fine=wood_albedo(base,zeros,zeros,gradient,zeros)
    np.testing.assert_allclose(fine[:,1]-fine[:,0],4.)
    assert np.max(worn-clean) < .38*np.max(np.array([125,110,92])-base)/2
    print('Wood albedo: reduced bleaching, longitudinal grain and fine pores passed')


def noise(rng, size, nx, ny):
    """Cyclic, smoothly interpolated value noise; no discontinuity at tile edges."""
    lattice=rng.uniform(-1,1,(ny,nx))
    x=np.arange(size)*nx/size
    y=np.arange(size)*ny/size
    ix=np.floor(x).astype(int); iy=np.floor(y).astype(int)
    fx=x-ix; fy=y-iy
    fx=fx*fx*(3-2*fx); fy=fy*fy*(3-2*fy)
    a=lattice[iy[:,None]%ny,ix[None,:]%nx]
    b=lattice[iy[:,None]%ny,(ix[None,:]+1)%nx]
    c=lattice[(iy[:,None]+1)%ny,ix[None,:]%nx]
    d=lattice[(iy[:,None]+1)%ny,(ix[None,:]+1)%nx]
    return (a*(1-fx)+b*fx)*(1-fy[:,None])+(c*(1-fx)+d*fx)*fy[:,None]


def relief_normal(height, metres=2.0):
    pixel=metres/height.shape[0]
    dx=(np.roll(height,-1,axis=1)-np.roll(height,1,axis=1))/(2*pixel)
    dy=(np.roll(height,-1,axis=0)-np.roll(height,1,axis=0))/(2*pixel)
    n=np.stack((-dx,dy,np.ones_like(height)),axis=-1)
    n/=np.linalg.norm(n,axis=2,keepdims=True)
    return np.uint8(np.clip(np.rint((n+1)*127.5),0,255))


def rgb8(a):
    return np.uint8(np.clip(np.rint(a),0,255))


def generate(out, materials, size=512):
    test_floor_plank_layout()
    test_floor_plank_grain()
    test_floor_plank_roughness()
    test_brick_layout()
    test_brick_relief()
    test_roof_tile_finish()
    test_roof_slate_grain()
    test_roof_albedo_macro_contrast()
    test_roof_roughness()
    test_plaster_albedo_macro_contrast()
    test_brick_albedo_macro_contrast()
    test_stone_albedo_macro_contrast()
    test_glass_finish()
    test_wood_albedo()
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    yy,xx=np.mgrid[0:size,0:size]
    u=(xx+.5)/size; v=(yy+.5)/size
    metrics={}
    for index,(key,spec) in enumerate(materials.items()):
        rng=np.random.default_rng(20261207+index*1009)
        broad=noise(rng,size,4,4)
        medium=noise(rng,size,16,16)
        fine=noise(rng,size,110,110)
        # Directional mineral deposits and running rain; broad stains remain
        # independent of micro-relief (a darker brick isn't necessarily deeper).
        runoff=np.clip(noise(rng,size,27,3)-.15,0,1)
        damp=np.clip(.72*broad+.28*noise(rng,size,9,6)-.12,0,1)
        base=np.asarray(spec["rgb"],dtype=float)
        color=base[None,None,:]+(broad*7+medium*3+fine*2)[...,None]
        height=.00018*fine+.00032*medium
        rough=spec["roughness"]+.025*medium+.018*fine
        if key=="brick":
            # 2 m UV repeat: eight 250 mm bricks, 28 courses of 71.4 mm.
            # Even row count makes the running bond continuous in both axes.
            rows,columns,dist=brick_layout(u,v)
            # Rounded/eroded brick corners, with an unchanged straight mortar profile.
            mortar=brick_face_weight(dist)
            brickvar=rng.uniform(-17,11,(BRICK_COURSES,BRICK_COLUMNS))[rows,columns]
            tone=rng.uniform(-1,1,(BRICK_COURSES,BRICK_COLUMNS))[rows,columns]
            color=brick_albedo(base,mortar,brickvar,tone,medium,fine,runoff,damp)
            height=brick_relief(dist,medium,fine)
            rough=.83+.10*(1-mortar)+.045*damp+.025*fine
        elif key=="plaster":
            # Pitted render with discolored damp patches; small spalled areas.
            chips=np.clip(noise(rng,size,31,29)+medium*.40-.61,0,1)
            color=plaster_albedo(base,broad,medium,fine,runoff,damp,chips)
            height=.001*medium+.00032*fine-.0025*chips
            rough=.88+.07*damp+.04*fine
        elif key in ("stone","trim"):
            vein=noise(rng,size,9,17)+.25*noise(rng,size,23,11)
            color=stone_albedo(base,broad,medium,fine,vein,runoff,damp)
            height=.00075*medium+.00033*fine
            rough=.80+.09*damp+.03*medium
        elif key=="wood":
            grain=noise(rng,size,82,5)*.8+noise(rng,size,23,3)*.2
            worn=np.clip(noise(rng,size,16,4)+broad*.35-.36,0,1)
            color=wood_albedo(base,grain,medium,fine,worn)
            height=.00035*grain+.00013*fine
            rough=.53+.24*worn+.04*medium
        elif key=="roof":
            # Staggered slate-like roofing seams and lichen; no photographic sky.
            patch=np.clip(noise(rng,size,22,17)-.5,0,1)
            joint,tile_tint,tile_relief=roof_tile_finish(u,v,rng)
            grain=roof_slate_grain(u,v,joint,rng)
            color=roof_albedo(base,broad,medium,fine,joint,tile_tint,patch)+grain[...,None]*4
            height=-.0028*(1-joint)+.00045*medium+tile_relief+.00022*grain
            rough=roof_roughness(joint,patch,medium,fine)
        elif key=="floor":
            # Inferred worn parquet: 500 x 125 mm boards in a 2 m repeat.
            # Periodic grain and staggered joints replace the generic flat finish.
            rows,cols,seam=floor_plank_layout(u,v)
            board=rng.uniform(-12,12,(FLOOR_ROWS,FLOOR_COLUMNS))[rows,cols]
            grain=floor_plank_grain(u,v,rng)
            joint=np.clip(seam/.004,0,1)
            joint=joint*joint*(3-2*joint)
            wear=np.clip(.6*broad+.4*medium,0,1)
            # At the joint, blend away plank-specific tint and grain as well as relief.
            color=base+(joint*(board+grain*9)+medium*3)[...,None]
            color-=((1-joint)*23)[...,None]
            color-=wear[...,None]*np.array([12,10,7])
            height=-.0012*(1-joint)+joint*(.00016*grain+.00008*fine)
            rough=floor_plank_roughness(joint,wear,grain)
        elif key=="metal":
            oxide=np.clip(noise(rng,size,12,7)+.4*broad-.32,0,1)
            color=base+(broad*7+medium*4+fine*2)[...,None]
            color=color*(1-oxide[...,None]*.52)+np.array([119,89,61])*oxide[...,None]*.52
            height=.00014*fine+.00031*oxide
            rough=.34+.37*oxide+.03*medium
        elif key=="glass":
            # A flat normal; clouded glass and streaks are optical, not bumps.
            color,rough=glass_finish(base,broad,medium,fine,runoff,damp)
            height=np.zeros((size,size),dtype=float)
        else:
            color-=damp[...,None]*np.array([18,16,12])
            height=.0005*medium+.00025*fine
            rough=.84+.08*damp+.03*medium
        rough=np.clip(rough,.06,.98)
        rgb=rgb8(color)
        normal=relief_normal(height)
        orm=np.empty((size,size,3),dtype=np.uint8)
        orm[:,:,0]=255;orm[:,:,1]=rgb8(rough*255);orm[:,:,2]=round(spec["metallic"]*255)
        Image.fromarray(rgb).save(out/(key+"_co.png"))
        Image.fromarray(normal).save(out/(key+"_nohq.png"))
        Image.fromarray(orm[:,:,1]).save(out/(key+"_roughness.png"))
        Image.fromarray(orm).save(out/(key+"_metallic_roughness.png"))
        metrics[key]={"albedo_stddev":round(float(rgb.astype(float).std(axis=(0,1)).mean()),3),
                      "roughness_range":[int(orm[:,:,1].min()),int(orm[:,:,1].max())],
                      "relief_range_mm":round(float(np.ptp(height))*1000,3),
                      "normal_sha_is_separate_from_color":True}
    (out/"weathering.json").write_text(json.dumps({
        "version":3,"texture_resolution":size,"uv_repeat_m":2.0,
        "roof_columns":ROOF_COLUMNS,"roof_courses":ROOF_COURSES,
        "floor_plank_length_mm":2000/FLOOR_COLUMNS,"floor_plank_width_mm":2000/FLOOR_ROWS,
        "brick_width_mm":2000/BRICK_COLUMNS,"brick_course_height_mm":round(2000/BRICK_COURSES,2),
        "weathering":"inferred, original procedural material art; not an observed building condition",
        "materials":metrics},indent=2)+"\n")
    return sorted(p.name for p in out.glob("*.png"))
