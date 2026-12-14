# Mesh drawings

A drawing can be made of a mesh: an STL, 3MF, OBJ, PLY, OFF, glTF or GLB, or AMF
file, or a STEP file that holds only triangles. It is the same drawing a solid part
gets (views, hidden lines, sections, dimensions, hole callouts, notes, the title
block), made from the faces SolidSeas finds in the triangles. A mesh records where
its facets are, not the part's design, so every mesh drawing is for reference only.
Its first note says so:

> REFERENCE ONLY - NOT FOR MANUFACTURE. MADE FROM A TRIANGLE MESH: SIZES ARE
> MEASURED FROM ITS FACETS.

The note is planned from the source, as the model note is, so it comes back when
the drawing is updated from its model, and it stays through checking and release.
The drawing file records that the part was read from triangles (`"mesh": true` in
its `model`, since a STEP file of triangles has the format `step`), and the checks
report a mesh drawing whose notes no longer start with REFERENCE ONLY as an error of
`R15.process`, so it cannot be released without it.

`solidseas drawing new bracket.stl --out DIR --pdf --dxf` makes one, and so do
File > New Drawing... and every Make Drawing entry of the viewer on a mesh file.
`docs/DRAWINGS.md` puts mesh sources in stage 4 (3.7); this page says what is built.

| Module | Holds |
|---|---|
| `drawing/meshmodel.py` | `model_of_mesh`: the faces and edges of one mesh, as a `BrepModel`; `MeshBody`; `sizes`, the lengths and diameters the unit is guessed from |
| `drawing/source.py` | `MESH_FORMATS`; the source of a mesh (`kind` `mesh`); `is_mesh` |
| `drawing/facegraph.py` | `from_bodies`, which merges the models of mesh bodies as it merges solids |
| `drawing/plan/notes.py` | `MESH_NOTE` |
| `drawing/plan/__init__.py` | a mesh part's overall size, for reference (below) |

## What is read

- **Bodies.** Each placed object of the file is a body, named as the file names it
  (`Body<n>` where it names none). A file of several objects, such as a 3MF build
  plate or a glTF scene, is drawn as one part with a body for each, every one
  chosen until the wizard's first page leaves some out.
- **Units.** 3MF, AMF and glTF state their unit. STL, OBJ, PLY and OFF do not, and
  are read in millimetres; the drawing's unit is then guessed from the part's
  sizes and confirmed, as for a Parasolid file.
- **No configurations and no material.** The title block's material is left to
  you.
- **Limits.** The file's triangles are counted against Drawing Settings > Limits
  (400,000 as it comes) before any face is looked for, and the faces and edges
  found against theirs.

## How the faces are found

`model_of_mesh` works on the welded mesh, in this order:

1. **Weld.** Corners within a billionth of the part's diagonal are one corner;
   triangles with no area, and repeats, are dropped.
2. **Sharp edges.** An edge is sharp where its two facets meet at more than 40
   degrees, and every edge on the mesh's rim or shared by more than two triangles
   is one. A sliver (a facet thinner than the fit tolerance) decides no edge: its
   normal is noise.
3. **Planar pieces.** Facets in one plane, within the fit tolerance, form a
   piece. The tolerance is 1e-5 of the part's diagonal or of its distance from the
   origin, whichever is larger, since a file of single-precision numbers carries
   noise in proportion to its coordinates.
4. **Smooth areas.** Pieces joined across edges that are not sharp form a smooth
   area: a hole, a fillet and the walls either side of it, a sculpted surface.
5. **Surfaces.** In each smooth area a cylinder, cone, sphere or torus is fitted to
   the whole area first, since most of a CAD part's smooth areas are one face (a
   hole, a countersink, a boss, an O-ring groove). Otherwise cylinders, cones,
   spheres and tori are grown from each piece in turn over its neighbours, as far
   as their corners lie on the surface, and the largest is kept. A fit is kept only
   with evidence:
   - three pieces at least;
   - three more corners than the surface has degrees of freedom: 8 for a cylinder,
     9 for a cone, 7 for a sphere, 10 for a torus (a cylinder passes through any
     five points);
   - corners that step round the axis evenly, as a tessellated arc's do (a wall
     with a thin facet either side lies on some large circle, as any isosceles
     trapezoid does); a torus of 40 corners or more is exempt, since an uneven
     tessellation does not step evenly and that many corners are evidence enough;
   - for a cylinder, corners that stand in rulings along its axis, or in rings of
     four or more round it (a mirrored sculpted mesh has half the freedom its
     corners seem to give, and some cylinder lying in its mirror plane fits a few
     of them; a cylinder between rings of different counts, beside a finely
     divided fillet, is a fan of facets whose corners stand in rings only);
   - for a torus, corners at four points of its cross section or more, stepping
     round it evenly (a cylinder and a little of the fillet beside it lie on some
     large circle through three);
   - unless the fit covers its whole smooth area, normals that turn through 20
     degrees, a cone on three heights and a sphere on three circles, about its
     pole or, for a band about its middle, about the band's own axis.

   A torus's axis is the line its facets' normals all meet, since every normal of a
   surface of revolution meets its axis. Where the facets are not a regular grid,
   that line is close but not exact, and the torus is then refined on its corners.
   A fillet at a shaft's shoulder can also take the shaft's axis. A sphere or a
   torus grows only over facets whose middle lies near it and whose normal agrees
   with it, so a flat end that meets a round along a ring is not taken in.

   A countersink or drill point with too few facets to give its own axis is
   fitted round an axis found already. Fits on one axis share it, and axes and
   plane normals within 1e-5 radians of the file's X, Y or Z axis are put on it.
6. **What is left.** A piece beside a fitted face (a wall between fillets), or one
   of four coplanar facets or more, is a plane. The rest of the area is a face of
   triangles: it is drawn, with its silhouettes, but not dimensioned.
7. **Edges.** Each run of edges between two faces is an edge of the model: a line
   between two planes, a circle on a cylinder's, cone's or torus's axis or through
   its points, otherwise the run of points. It is convex, concave or tangent as it
   would be in the solid.
8. **Time.** The fitting keeps to the seconds of the source stage (Drawing
   Settings > Limits). Small areas go first; when the seconds pass, the faces not
   yet fitted are faces of triangles, and the drawing's warnings say so.

A sculpted area that fits nothing for 300 pieces in a row is left as triangles
without trying the rest of it, so a sculpted model of 40,000 triangles is read in
about 2 seconds and drawn in about 5.

## What the drawing says

- **The note**, first among the notes on every level (fully defined, simplified,
  Express).
- **The overall size**, for reference, along each axis with an end that lies on
  triangles alone, where no fitted face gives a size to dimension to: a
  reference dimension where a view shows both ends as lines, otherwise a note,
  `OVERALL SIZE (REF): L X W X H`. A mesh exported from CAD has every face fitted,
  so its drawing has no such size, and states what the solid's drawing states.
- **Sizes from the fitted surfaces.** A hole of 24 facets is the circle through
  its corners, so its diameter is the design's within the file's rounding; a plane
  is where its corners are on average.
- **An open mesh** (a facet missing) is drawn as a sheet, with the warning "the
  mesh is not closed: hidden lines and sections may be wrong".

## What it does not find

- Faces that are not planes, cylinders, cones, spheres or tori: variable fillets,
  splines. They are faces of triangles.
- A cylinder beside a tangent sphere or torus whose first facets happen to lie in
  the plane of the cylinder's facets, as equal angle steps can make them: the
  cylinder is read as flat facets. A ball-ended shaft exported at 15 or 30 degrees
  is one; at a finer setting it is read whole.
- Faces in a scan or a remeshed or decimated file, whose corners are further off
  the surface than the fit tolerance. Such a part is drawn with its views and its
  overall size.
- Threads and text modelled in the mesh are geometry, drawn as they are.

## Measured

- The ten synthetic parts of the golden set (`docs/drawings/goldens.md`),
  tessellated and written as single-precision STL in millimetres at 30, 15, 5
  and 10 degrees (the last with a 0.01 mm chord): every dimension, its value and
  its text, as the drawing from the solid states them
  (`tests/test_drawing_mesh.py`). So are a rounded pocket and a slot at 30
  degrees.
- The seven turned parts of the golden set, and a disc with rounded edges, a shaft
  with a full-round O-ring groove and a bushing with a rounded edge, at 15
  degrees, the last three and the filleted shaft at 30 and at 10 with a 0.01 mm
  chord too: the same statement as the solid's, each round, fillet and groove a
  torus of the solid's radii.
- The box SOLIDWORKS exported as STL and 3MF: the same plan as its `.SLDPRT`.
- A model of the parts above reads in 0.1 to 1 second; the drawing takes as long
  as the solid's.
