// Constants above this template come from the exact asset and the Object Spawner entry.
Building g_BerlinProbeHouse;

void BerlinProbeLog(string event)
{
    Print(PROBE_PREFIX + event);
}

// Require a hit on the target object when blocked. For an open doorway, any hit is a failure.
bool BerlinProbeDoorway(bool blocked)
{
    set<Object> hits = new set<Object>();
    vector position;
    vector normal;
    int component;
    bool hit = DayZPhysics.RaycastRV(PROBE_OUTSIDE, PROBE_INSIDE, position, normal, component, hits, null, null, true, false, ObjIntersectGeom, 0.04);
    if (!blocked)
        return !hit;
    return hit && hits.Find(g_BerlinProbeHouse) >= 0 && vector.Distance(position, PROBE_DOOR) < 0.18;
}

bool BerlinProbeRoadwayAt(vector point)
{
    SurfaceDetectionParameters query = new SurfaceDetectionParameters();
    SurfaceDetectionResult result = new SurfaceDetectionResult();
    query.type = SurfaceDetectionType.Roadway;
    query.rsd = RoadSurfaceDetection.UNDER;
    query.position = point + "0 0.5 0";
    if (!g_Game.GetSurface(query, result))
        return false;
    return result.object == g_BerlinProbeHouse && Math.AbsFloat(result.height - point[1]) <= 0.08;
}

void BerlinProbeReclosed()
{
    if (!g_BerlinProbeHouse.IsDoorClosed(0) || !BerlinProbeDoorway(true))
    {
        BerlinProbeLog("FAIL_RECLOSE");
        return;
    }
    BerlinProbeLog("RECLOSED_BLOCKED");
    BerlinProbeLog("PASS");
}

void BerlinProbeOpen()
{
    if (!g_BerlinProbeHouse.IsDoorOpen(0) || !BerlinProbeDoorway(false))
    {
        BerlinProbeLog("FAIL_OPEN");
        return;
    }
    BerlinProbeLog("OPEN_CLEAR");
    g_BerlinProbeHouse.CloseDoor(0);
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinProbeReclosed, 3000, false);
}

void BerlinProbeClosed()
{
    if (!g_BerlinProbeHouse.IsDoorClosed(0) || !BerlinProbeDoorway(true))
    {
        BerlinProbeLog("FAIL_CLOSED");
        return;
    }
    BerlinProbeLog("CLOSED_BLOCKED");
    if (!BerlinProbeRoadwayAt(PROBE_FLOOR))
    {
        BerlinProbeLog("FAIL_ROADWAY");
        return;
    }
    BerlinProbeLog("ROADWAY_SUPPORTED");
    if (PROBE_HAS_UPPER)
    {
        if (!BerlinProbeUpperRoadways())
        {
            BerlinProbeLog("FAIL_UPPER_ROADWAY");
            return;
        }
        BerlinProbeLog("UPPER_ROADWAY_SUPPORTED");
    }
    g_BerlinProbeHouse.OpenDoor(0);
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinProbeOpen, 3000, false);
}

void BerlinProbeSpawn()
{
    g_BerlinProbeHouse = Building.Cast(g_Game.CreateObjectEx(PROBE_CLASS, PROBE_POS, ECE_KEEPHEIGHT | ECE_NOLIFETIME | ECE_CREATEPHYSICS));
    if (!g_BerlinProbeHouse || g_BerlinProbeHouse.GetType() != PROBE_CLASS || g_BerlinProbeHouse.GetDoorCount() != 1)
    {
        BerlinProbeLog("FAIL_SPAWN");
        return;
    }
    g_BerlinProbeHouse.SetOrientation("0 0 0");
    if (vector.Distance(PROBE_POS, g_BerlinProbeHouse.ModelToWorld("0 0 0")) > 0.025)
    {
        BerlinProbeLog("FAIL_PLACEMENT");
        return;
    }
    BerlinProbeLog("PLACED");
    g_BerlinProbeHouse.CloseDoor(0);
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinProbeClosed, 3000, false);
}

void main()
{
    string world = g_Game.GetWorldName();
    world.ToLower();
    if (world != "berlinfull" || !g_Game.GetWorld() || g_Game.GetWorld().GetWorldSize() != 49152)
    {
        BerlinProbeLog("FAIL_WORLD");
        return;
    }
    BerlinProbeLog("WORLD");
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinProbeSpawn, 4000, false);
}

Mission CreateCustomMission(string path)
{
    return new MissionServer();
}
