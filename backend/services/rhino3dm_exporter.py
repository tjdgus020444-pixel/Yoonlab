from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import rhino3dm

from .geometry_builder import MeshLayer, PlanarPolySpec, SiteMeshModel, Vec3

RGBA = Tuple[int, int, int, int]

USAGE_LAYER_INFO: Dict[str, Tuple[str, RGBA]] = {
    "residential": ("Buildings::Residential", (235, 235, 235, 255)),
    "commercial": ("Buildings::Commercial", (210, 220, 235, 255)),
    "office": ("Buildings::Office", (195, 210, 228, 255)),
    "public": ("Buildings::Public", (232, 220, 200, 255)),
    "industrial": ("Buildings::Industrial", (200, 200, 205, 255)),
    "other": ("Buildings::Other", (245, 245, 245, 255)),
}


def _add_layer(
    model: rhino3dm.File3dm,
    name: str,
    color: RGBA,
    parent_id=None,
) -> int:
    layer = rhino3dm.Layer()
    layer.Name = name
    layer.Color = color
    if parent_id is not None:
        layer.ParentLayerId = parent_id
    return model.Layers.Add(layer)


def _mesh_from_layer(src: MeshLayer) -> rhino3dm.Mesh:
    mesh = rhino3dm.Mesh()
    for vx, vy, vz in src.vertices:
        mesh.Vertices.Add(vx, vy, vz)
    for i0, i1, i2 in src.faces:
        mesh.Faces.AddFace(i0, i1, i2)
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh


def _brep_from_mesh_layer(src: MeshLayer) -> Optional[rhino3dm.Brep]:
    if not src.faces:
        return None
    mesh = _mesh_from_layer(src)
    return rhino3dm.Brep.CreateFromMesh(mesh, True)


def _brep_from_planar_spec(spec: PlanarPolySpec) -> Optional[rhino3dm.Brep]:
    """
    Create a completely seam-free single-face Planar Surface Brep (with or without holes)
    when thickness == 0, or a Solid Extrusion Brep when thickness > 0.
    """
    if len(spec.outer) < 3:
        return None
    z = spec.z_base
    outer_pts = [rhino3dm.Point3d(x, y, z) for x, y in spec.outer]
    outer_pts.append(outer_pts[0])
    outer_crv = rhino3dm.PolylineCurve(outer_pts)

    if spec.thickness > 0.0:
        ext = rhino3dm.Extrusion.Create(outer_crv, spec.thickness, True)
        if ext is None:
            return None
        for hole in spec.holes:
            if len(hole) < 3:
                continue
            h_pts = [rhino3dm.Point3d(x, y, z) for x, y in hole]
            h_pts.append(h_pts[0])
            ext.AddInnerProfile(rhino3dm.PolylineCurve(h_pts))
        return ext.ToBrep(True)

    # Pure 0-thickness Surface (even with inner holes!)
    if spec.holes:
        ext = rhino3dm.Extrusion.Create(outer_crv, 0.1, True)
        if ext is None:
            return None
        for hole in spec.holes:
            if len(hole) < 3:
                continue
            h_pts = [rhino3dm.Point3d(x, y, z) for x, y in hole]
            h_pts.append(h_pts[0])
            ext.AddInnerProfile(rhino3dm.PolylineCurve(h_pts))
        solid = ext.ToBrep(True)
        if solid is None:
            return None
        # Extract only the single planar bottom cap face sitting at exact Z = spec.z_base
        for face in solid.Faces:
            bb = face.GetBoundingBox()
            if abs(bb.Min.Z - z) < 1e-3 and abs(bb.Max.Z - z) < 1e-3:
                single = face.DuplicateFace(False)
                if single is not None:
                    return single
        return solid

    plane = rhino3dm.Plane(rhino3dm.Point3d(0, 0, z), rhino3dm.Vector3d(0, 0, 1))
    return rhino3dm.Brep.CreateTrimmedPlane(plane, outer_crv)


def _build_terrain_brep(
    grid_pts: List[List[Vec3]], is_flat: bool
) -> Optional[rhino3dm.Brep]:
    """
    Build a clean Terrain Brep:
    - Flat terrain: single 4-corner Planar Brep (zero internal seams or isocurves).
    - Sloped terrain: single smooth NURBS Surface Brep.
    """
    rows = len(grid_pts)
    cols = len(grid_pts[0]) if rows > 0 else 0
    if rows < 2 or cols < 2:
        return None

    if is_flat:
        p00 = grid_pts[0][0]
        p10 = grid_pts[0][cols - 1]
        p11 = grid_pts[rows - 1][cols - 1]
        p01 = grid_pts[rows - 1][0]
        z = p00[2]
        loop = rhino3dm.PolylineCurve(
            [
                rhino3dm.Point3d(p00[0], p00[1], z),
                rhino3dm.Point3d(p10[0], p10[1], z),
                rhino3dm.Point3d(p11[0], p11[1], z),
                rhino3dm.Point3d(p01[0], p01[1], z),
                rhino3dm.Point3d(p00[0], p00[1], z),
            ]
        )
        plane = rhino3dm.Plane(rhino3dm.Point3d(0, 0, z), rhino3dm.Vector3d(0, 0, 1))
        return rhino3dm.Brep.CreateTrimmedPlane(plane, loop)

    order_u = min(3, cols)
    order_v = min(3, rows)
    ns = rhino3dm.NurbsSurface.Create(3, False, order_u, order_v, cols, rows)
    if ns is None:
        return None

    for r in range(rows):
        for c in range(cols):
            x, y, z = grid_pts[r][c]
            ns.Points[c, r] = rhino3dm.Point4d(x, y, z, 1.0)

    ns.KnotsU.CreateUniformKnots(1.0)
    ns.KnotsV.CreateUniformKnots(1.0)
    return rhino3dm.Brep.CreateFromSurface(ns)


def _build_base_side_breps(
    grid_pts: List[List[Vec3]],
    bottom_z: float,
    is_flat: bool,
) -> List[rhino3dm.Brep]:
    rows = len(grid_pts)
    cols = len(grid_pts[0]) if rows > 0 else 0
    if rows < 2 or cols < 2 or bottom_z >= 0:
        return []

    p00 = grid_pts[0][0]
    p10 = grid_pts[0][cols - 1]
    p11 = grid_pts[rows - 1][cols - 1]
    p01 = grid_pts[rows - 1][0]

    # Always build 4 open side walls + bottom cap (NO top cap at Z=0!)
    # so ModelBase NEVER overlaps Roads, Sidewalks, or ParcelBlocks on Z=0.
    breps: List[rhino3dm.Brep] = []

    def add_ruled_wall(edge_pts: List[Vec3]) -> None:
        top_crv = rhino3dm.PolylineCurve([rhino3dm.Point3d(*p) for p in edge_pts])
        bot_crv = rhino3dm.PolylineCurve(
            [rhino3dm.Point3d(p[0], p[1], bottom_z) for p in edge_pts]
        )
        srf = rhino3dm.NurbsSurface.CreateRuledSurface(top_crv, bot_crv)
        if srf is not None:
            b = rhino3dm.Brep.CreateFromSurface(srf)
            if b is not None:
                breps.append(b)

    add_ruled_wall([grid_pts[0][c] for c in range(cols)])
    add_ruled_wall([grid_pts[rows - 1][c] for c in range(cols - 1, -1, -1)])
    add_ruled_wall([grid_pts[r][0] for r in range(rows - 1, -1, -1)])
    add_ruled_wall([grid_pts[r][cols - 1] for r in range(rows)])

    bot_loop = rhino3dm.PolylineCurve(
        [
            rhino3dm.Point3d(p00[0], p00[1], bottom_z),
            rhino3dm.Point3d(p10[0], p10[1], bottom_z),
            rhino3dm.Point3d(p11[0], p11[1], bottom_z),
            rhino3dm.Point3d(p01[0], p01[1], bottom_z),
            rhino3dm.Point3d(p00[0], p00[1], bottom_z),
        ]
    )
    plane = rhino3dm.Plane(
        rhino3dm.Point3d(0, 0, bottom_z),
        rhino3dm.Vector3d(0, 0, -1),
    )
    cap = rhino3dm.Brep.CreateTrimmedPlane(plane, bot_loop)
    if cap is not None:
        breps.append(cap)

    return breps


def export_3dm_bytes(site: SiteMeshModel) -> bytes:
    """
    Create a clean native Rhino 3DM file (Meters, Z-Up) with 100% Polysurfaces/Surfaces (Breps)
    organized strictly into the 11 requested architectural site layers:
      1. Roads                (도로)
      2. Sidewalks            (인도)
      3. Rivers               (하천)
      4. Sea                  (바다)
      5. Greenery             (녹지/산)
      6. Parcels              (일반 필지)
      7. Curbs                (연석)
      8. Buildings            (건물 - 용도별 하위 레이어)
      9. RoadMarkings_White   (도로표시 흰색 - 횡단보도/차선/화살표)
     10. RoadMarkings_Yellow  (도로표시 노랑색 - 중앙선/황색선)
     11. Railways_Bridges     (철도/교량)
    """
    doc = rhino3dm.File3dm()
    doc.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Meters

    roads_idx = _add_layer(doc, "Roads", (128, 132, 138, 255))
    sidewalks_idx = _add_layer(doc, "Sidewalks", (64, 68, 74, 255))
    rivers_idx = _add_layer(doc, "Rivers", (145, 195, 228, 255))
    sea_idx = _add_layer(doc, "Sea", (175, 200, 218, 255))
    greenery_idx = _add_layer(doc, "Greenery", (180, 208, 174, 255))
    parcels_idx = _add_layer(doc, "Parcels", (235, 235, 235, 255))
    curbs_idx = _add_layer(doc, "Curbs", (155, 158, 165, 255))
    bldg_parent_idx = _add_layer(doc, "Buildings", (40, 40, 40, 255))
    markings_white_idx = _add_layer(doc, "RoadMarkings_White", (250, 250, 250, 255))
    markings_yellow_idx = _add_layer(doc, "RoadMarkings_Yellow", (245, 198, 45, 255))
    rail_bridge_idx = _add_layer(doc, "Railways_Bridges", (110, 114, 122, 255))

    bldg_parent_id = doc.Layers[bldg_parent_idx].Id
    usage_layer_indices: Dict[str, int] = {}
    for cat, (full_name, col) in USAGE_LAYER_INFO.items():
        short_name = full_name.split("::")[-1]
        usage_layer_indices[cat] = _add_layer(doc, short_name, col, bldg_parent_id)

    def make_attr(
        layer_index: int, name: Optional[str] = None, hide_isocurves: bool = True
    ) -> rhino3dm.ObjectAttributes:
        attr = rhino3dm.ObjectAttributes()
        attr.LayerIndex = layer_index
        if hide_isocurves:
            attr.WireDensity = -1  # Hide surface isocurve wires in Rhino
        if name:
            attr.Name = name
        return attr

    # 1. General Parcels (일반 필지)
    if site.is_flat_terrain and site.clean_parcel_polys:
        for idx, pspec in enumerate(site.clean_parcel_polys):
            pbrep = _brep_from_planar_spec(pspec)
            if pbrep is not None:
                doc.Objects.AddBrep(pbrep, make_attr(parcels_idx, f"Parcel_{idx + 1}"))
    elif site.is_flat_terrain and site.clean_terrain_polys:
        for idx, tspec in enumerate(site.clean_terrain_polys):
            tbrep = _brep_from_planar_spec(tspec)
            if tbrep is not None:
                doc.Objects.AddBrep(tbrep, make_attr(parcels_idx, f"Parcel_{idx + 1}"))
    else:
        parcel_brep = _brep_from_mesh_layer(site.terrain)
        if parcel_brep is not None:
            doc.Objects.AddBrep(parcel_brep, make_attr(parcels_idx, "Parcels"))

    # 2. Ground & Infrastructure layers (prefer seam-free planar/extruded Breps on flat terrain)
    def add_clean_or_mesh_layer(
        clean_specs: List[PlanarPolySpec],
        fallback_mesh: MeshLayer,
        layer_idx: int,
        label: str,
    ) -> None:
        if site.is_flat_terrain and clean_specs:
            added_any = False
            for idx, spec in enumerate(clean_specs):
                brep = _brep_from_planar_spec(spec)
                if brep is not None:
                    doc.Objects.AddBrep(brep, make_attr(layer_idx, f"{label}_{idx + 1}"))
                    added_any = True
            if added_any:
                return
        brep = _brep_from_mesh_layer(fallback_mesh)
        if brep is not None:
            doc.Objects.AddBrep(brep, make_attr(layer_idx, label))

    add_clean_or_mesh_layer(site.clean_road_polys, site.roads, roads_idx, "Roads")
    add_clean_or_mesh_layer(site.clean_sidewalk_polys, site.sidewalks, sidewalks_idx, "Sidewalks")
    add_clean_or_mesh_layer(site.clean_water_polys, site.water, rivers_idx, "Rivers")
    add_clean_or_mesh_layer(site.clean_sea_polys, site.sea, sea_idx, "Sea")
    add_clean_or_mesh_layer(site.clean_greenery_polys, site.greenery, greenery_idx, "Greenery")

    # Curbs (연석) — always exported cleanly on its own layer
    curb_brep = _brep_from_mesh_layer(site.curbs)
    if curb_brep is not None:
        doc.Objects.AddBrep(curb_brep, make_attr(curbs_idx, "Curbs"))

    # Road Markings (White & Yellow) + Railways/Bridges
    add_clean_or_mesh_layer(site.clean_marking_polys, site.road_markings, markings_white_idx, "RoadMarkings_White")
    add_clean_or_mesh_layer(site.clean_centerline_polys, site.centerlines, markings_yellow_idx, "RoadMarkings_Yellow")
    add_clean_or_mesh_layer(site.clean_rail_bridge_polys, site.railways_bridges, rail_bridge_idx, "Railways_Bridges")

    # 3. Buildings as native Closed Solid Polysurfaces (Brep)
    for b in site.building_specs:
        if len(b.outer) < 3:
            continue
        pts = [rhino3dm.Point3d(x, y, b.z_bottom) for x, y in b.outer]
        pts.append(pts[0])
        profile = rhino3dm.PolylineCurve(pts)
        extrude_h = float(b.z_top - b.z_bottom)
        if extrude_h < 0.5:
            continue

        ext = rhino3dm.Extrusion.Create(profile, extrude_h, True)
        if ext is None:
            continue
        brep = ext.ToBrep(True)
        if brep is None:
            continue

        layer_idx = usage_layer_indices.get(b.usage_category, usage_layer_indices["other"])
        attr = make_attr(layer_idx, b.name)
        attr.SetUserString("osm_id", b.id)
        attr.SetUserString("usage", b.usage_label)
        attr.SetUserString("height_m", f"{b.height:.1f}")
        attr.SetUserString("area_sqm", f"{b.area_sqm:.1f}")
        if b.levels is not None:
            attr.SetUserString("levels", f"{b.levels:g}")
        doc.Objects.AddBrep(brep, attr)

    with tempfile.NamedTemporaryFile(suffix=".3dm", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        doc.Write(str(tmp_path), 7)
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)
