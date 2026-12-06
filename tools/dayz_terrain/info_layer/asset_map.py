"""Which model stands on which data point. Shared by place_assets.py.

Berlin kit models (asset_kit.py / obj_import.py, riffy\\berlinfull\\models\\kit) are preferred; vanilla DayZ models
(every DayZ install has them) remain only where the kit has nothing yet (benches, post boxes, fountains, toilets) and
for trees.

POINT_MODELS: layer -> (model or "lamp", orientation). Orientation: "road" = front (+z) faces the nearest road line,
"line" = long axis along the nearest path/curb, None = as is. "lamp" is resolved by street class in place_assets.py.
"""

M = "dz\\structures\\residential\\misc\\"
KIT = "riffy\\berlinfull\\models\\kit\\"

LAMP_MAIN = KIT + "berlin_peitschenmast.p3d"      # main roads (Berlin street class I-III)
LAMP_SIDE = KIT + "berlin_gaslaterne.p3d"         # side streets, squares, parks
MAIN_CLASSES = {"I", "II", "III"}

POINT_MODELS = {
    "street_lamp": ("lamp", "road"),
    "traffic_signals": (KIT + "berlin_ampel.p3d", "road"),
    "bench": (M + "misc_bench1.p3d", "line"),
    "waste_basket": (KIT + "berlin_papierkorb.p3d", "road"),
    "advertising": (KIT + "berlin_litfass.p3d", None),
    "post_box": (M + "misc_postbox1.p3d", "road"),
    "fountain": (M + "misc_fountain.p3d", None),
    "toilets": (M + "misc_toilet_mobile.p3d", "road"),
    "bus_stop": (KIT + "berlin_haltestelle_bvg.p3d", "road"),
    "tram_stop": (KIT + "berlin_haltestelle_bvg.p3d", "road"),
}

# StVO codes the kit has a model for (asset_kit.ASSETS berlin_vz_*)
KIT_SIGNS = {"206", "205", "101", "306", "274-30", "274-50", "250", "267", "283", "286", "314", "350", "220", "222",
             "209", "224", "237", "240", "241", "244.1", "357", "229", "274.1-20", "314.1"}


def sign_model(props):
    """first StVO code of the traffic_sign tag that the kit has; None = unknown or no code (place nothing)"""
    tag = str(props.get("traffic_sign") or "")
    for part in tag.replace(";", ",").split(","):
        code = part.strip().removeprefix("DE:").split("[")[0]
        for cand in (code, code.split("-")[0]):
            if cand in KIT_SIGNS:
                return KIT + "berlin_vz_" + cand.replace("-", "_").replace(".", "_") + ".p3d"
    return None


T = "dz\\plants\\tree\\"
TB = "dz\\plants_bliss\\tree\\"
TREES = {
    "Ahorn": TB + "t_acer_2s_summer.p3d", "Linde": T + "t_town_1s.p3d", "Eiche": T + "t_quercusrobur_2s.p3d",
    "Buche": T + "t_fagussylvatica_2s.p3d", "Hainbuche": T + "t_carpinus_2s.p3d", "Ulme": T + "t_carpinus_2s.p3d",
    "Rosskastanie": T + "t_juglansregia_2s.p3d", "Platane": T + "t_juglansregia_3s.p3d",
    "Esche": T + "t_fraxinusexcelsior_2s.p3d", "Robinie": T + "t_robiniapseudoacacia_2s.p3d",
    "Schnurbaum": T + "t_robiniapseudoacacia_2s.p3d", "Gleditschie": T + "t_robiniapseudoacacia_2s.p3d",
    "Birke": T + "t_betulapendula_2s.p3d", "Erle": T + "t_betulapendula_2f.p3d", "Pappel": T + "t_populusnigra_3s.p3d",
    "Weide": T + "t_salixalba_2s.p3d", "Kiefer": T + "t_pinussylvestris_2s.p3d", "Fichte": T + "t_piceaabies_2s.p3d",
    "Apfel": T + "t_malusdomestica_2s.p3d", "Birne": T + "t_pyruscommunis_2s.p3d", "Kirsche": T + "t_prunusdomestica_2s.p3d",
}
TREE_DEFAULT = T + "t_town_1sb.p3d"


def tree_model(props):
    return TREES.get(props.get("gattung_deutsch"), TREE_DEFAULT)
