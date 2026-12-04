// The generator appends the measured route and world definitions.
class BerlinGateRoute
{
    string m_Id;
    vector m_Start;
    vector m_Finish;
    float m_Threshold;
    bool m_Block;

    void BerlinGateRoute(string id, vector start, vector finish, float threshold, bool block)
    {
        m_Id = id;
        m_Start = start;
        m_Finish = finish;
        m_Threshold = threshold;
        m_Block = block;
    }
}

float BerlinGateXZDot(vector a, vector b)
{
    return a[0] * b[0] + a[2] * b[2];
}

bool BerlinGateSupport(vector point)
{
    float terrain = g_Game.SurfaceY(point[0], point[2]);
    if (g_Game.SurfaceIsPond(point[0], point[2]) || g_Game.SurfaceIsSea(point[0], point[2]))
        return false;
    SurfaceDetectionParameters query = new SurfaceDetectionParameters();
    SurfaceDetectionResult surface = new SurfaceDetectionResult();
    query.type = SurfaceDetectionType.Scenery;
    point[1] = terrain + 0.9;
    query.position = point;
    query.includeWater = false;
    if (!g_Game.GetSurface(query, surface))
        return false;
    return !surface.aboveWater && Math.AbsFloat(surface.height - terrain) <= 0.08;
}

bool BerlinGateGroundRay(vector point)
{
    float terrain = g_Game.SurfaceY(point[0], point[2]);
    vector start = point;
    vector finish = point;
    start[1] = terrain + 0.9;
    finish[1] = terrain - 0.9;
    vector position;
    vector normal;
    int component;
    // The engine exposes contactDir for object hits only, not for ground-only rays.
    bool hit = DayZPhysics.RaycastRV(start, finish, position, normal, component, null, null, null, false, true, ObjIntersectGeom);
    return hit && Math.AbsFloat(position[1] - terrain) <= 0.08;
}

bool BerlinGateClearRay(vector start, vector finish, int layer)
{
    vector position;
    vector normal;
    int component;
    return !DayZPhysics.RaycastRV(start, finish, position, normal, component, null, null, null, true, false, layer, 0.04);
}

bool BerlinGateSurveyPoint(vector point)
{
    return Math.AbsFloat(g_Game.SurfaceY(point[0], point[2]) - point[1]) <= 0.08 && BerlinGateSupport(point);
}

void BerlinGateCheckLane(string id, vector start, vector middle, vector finish, vector lateral)
{
    int supports;
    int clearRays;
    int groundRays;
    for (int side = -1; side <= 1; side++)
    {
        vector offset = lateral * (0.7 * side);
        vector a = start + offset;
        vector b = finish + offset;
        for (int n = 0; n <= 8; n++)
        {
            vector point = a + (b - a) * (n * 0.125);
            if (BerlinGateSupport(point))
                supports++;
            if (BerlinGateGroundRay(point))
                groundRays++;
        }
        for (int level = 0; level < 4; level++)
        {
            float up = 0.27 + level * 0.55;
            a[1] = g_Game.SurfaceY(a[0], a[2]) + up;
            b[1] = g_Game.SurfaceY(b[0], b[2]) + up;
            if (BerlinGateClearRay(a, b, ObjIntersectGeom))
                clearRays++;
            if (BerlinGateClearRay(b, a, ObjIntersectGeom))
                clearRays++;
            if (BerlinGateClearRay(a, b, ObjIntersectFire))
                clearRays++;
            if (BerlinGateClearRay(b, a, ObjIntersectFire))
                clearRays++;
        }
    }
    int surveyPoints;
    if (BerlinGateSurveyPoint(start))
        surveyPoints++;
    if (BerlinGateSurveyPoint(middle))
        surveyPoints++;
    if (BerlinGateSurveyPoint(finish))
        surveyPoints++;
    Print(string.Format("[Berlin Gate Probe] LANE id=%1 supports=%2 clearRays=%3 surveyPoints=%4 groundRays=%5", id, supports, clearRays, surveyPoints, groundRays));
}

bool BerlinGateKnownWall(vector start, vector finish, int layer)
{
    start[1] = g_Game.SurfaceY(start[0], start[2]) + 1.05;
    finish[1] = g_Game.SurfaceY(finish[0], finish[2]) + 1.05;
    vector position;
    vector normal;
    int component;
    set<Object> hits = new set<Object>();
    if (!DayZPhysics.RaycastRV(start, finish, position, normal, component, hits, null, null, true, false, layer))
        return false;
    vector offset = position - start;
    vector heading = finish - start;
    heading[1] = 0;
    float distance = BerlinGateXZDot(offset, heading.Normalized());
    if (distance < 0.82 || distance > 1.16)
        return false;
    foreach (Object hit : hits)
    {
        if (!hit)
            continue;
        string name = hit.GetType();
        string model = hit.GetShapeName();
        name.ToLower();
        model.ToLower();
        if (name == "land_berlin_brandenburger_tor_mitte_sued" || model.Contains("berlin_brandenburger_tor_mitte_sued"))
            return true;
    }
    return false;
}

class BerlinGateWalker
{
    BerlinGateRoute m_Route;
    PlayerBase m_Actor;
    vector m_Direction;
    vector m_Previous;
    float m_Progress;
    float m_MaxProgress;
    float m_MaxFrame;
    float m_MaxDrift;
    int m_Ticks;
    int m_OnFoot;
    int m_Stalled;
    bool m_CrossedMid;
    bool m_Finished;

    void Begin(BerlinGateRoute route)
    {
        m_Route = route;
        vector start = route.m_Start;
        start[1] = g_Game.SurfaceY(start[0], start[2]) + 0.05;
        m_Actor = PlayerBase.Cast(g_Game.CreatePlayer(null, "SurvivorM_Mirek", start, 0, "NONE"));
        if (!m_Actor)
        {
            Finish("SPAWN_FAILED");
            return;
        }
        m_Direction = route.m_Finish - route.m_Start;
        m_Direction[1] = 0;
        m_Direction.Normalize();
        m_Previous = m_Actor.GetPosition();
        vector wrongSpawn = m_Previous - start;
        wrongSpawn[1] = 0;
        if (wrongSpawn.Length() > 0.25)
        {
            Finish("WRONG_SPAWN");
            return;
        }
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(Step, 100, true);
    }

    void Step()
    {
        m_Ticks++;
        if (!m_Actor || !m_Actor.IsAlive() || m_Ticks > 155)
        {
            Finish("INCOMPLETE");
            return;
        }
        vector pos = m_Actor.GetPosition();
        vector delta = pos - m_Route.m_Start;
        float progress = BerlinGateXZDot(delta, m_Direction);
        float drift = Math.AbsFloat(delta[0] * m_Direction[2] - delta[2] * m_Direction[0]);
        vector frameMove = pos - m_Previous;
        frameMove[1] = 0;
        m_MaxFrame = Math.Max(m_MaxFrame, frameMove.Length());
        m_MaxDrift = Math.Max(m_MaxDrift, drift);
        bool lostSupport = Math.AbsFloat(pos[1] - g_Game.SurfaceY(pos[0], pos[2])) > 0.55;
        if (m_MaxFrame > 0.85 || m_MaxDrift > 0.82 || m_Actor.IsInWater() || m_Actor.IsInTransport() || lostSupport)
        {
            Finish("LEFT_MEASURED_DRY_PATH");
            return;
        }
        if (m_Actor.GetCommand_Move())
            m_OnFoot++;
        if (m_Progress < m_Route.m_Threshold && progress >= m_Route.m_Threshold)
            m_CrossedMid = true;
        if (Math.AbsFloat(progress - m_Progress) < 0.018)
            m_Stalled++;
        else
            m_Stalled = 0;
        m_Progress = progress;
        m_MaxProgress = Math.Max(m_MaxProgress, progress);
        m_Previous = pos;
        if (m_Route.m_Block && (m_MaxProgress > 1.15 || m_CrossedMid))
        {
            Finish("PASSED_SOLID_WALL");
            return;
        }
        if (m_Route.m_Block && m_OnFoot > 6 && m_MaxProgress >= 0.23 && m_Stalled >= 24)
        {
            Finish("BLOCKED_AS_EXPECTED");
            return;
        }
        if (!m_Route.m_Block && progress >= 15.55 && m_CrossedMid && m_OnFoot > 8)
        {
            Finish("PHYSICALLY_CROSSED");
            return;
        }
        HumanInputController input = m_Actor.GetInputController();
        if (!input)
        {
            Finish("NO_INPUT_CONTROLLER");
            return;
        }
        vector forward = m_Route.m_Finish - pos;
        forward[1] = 0;
        m_Actor.SetDirection(forward.Normalized());
        input.OverrideMovementAngle(HumanInputControllerOverrideType.ENABLED, 0);
        input.OverrideMovementSpeed(HumanInputControllerOverrideType.ENABLED, 2.0);
    }

    void Finish(string result)
    {
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(Step);
        if (m_Actor)
            g_Game.ObjectDelete(m_Actor);
        int midpoint = 0;
        if (m_CrossedMid)
            midpoint = 1;
        string movement = string.Format("progress=%1 onFoot=%2 samples=%3 midpoint=%4 maxStep=%5 maxDrift=%6", m_MaxProgress, m_OnFoot, m_Ticks, midpoint, m_MaxFrame, m_MaxDrift);
        Print(string.Format("[Berlin Gate Probe] ACTOR id=%1 result=%2 %3", m_Route.m_Id, result, movement));
        m_Finished = true;
    }
}

ref array<ref BerlinGateRoute> g_BerlinGateRoutes = new array<ref BerlinGateRoute>();
ref BerlinGateWalker g_BerlinGateWalker;
int g_BerlinGateRouteIndex;

void BerlinGateNext()
{
    if (g_BerlinGateWalker && !g_BerlinGateWalker.m_Finished)
        return;
    if (g_BerlinGateRouteIndex == g_BerlinGateRoutes.Count())
    {
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(BerlinGateNext);
        Print("[Berlin Gate Probe] result=PROBE_DONE");
        return;
    }
    g_BerlinGateWalker = new BerlinGateWalker();
    g_BerlinGateWalker.Begin(g_BerlinGateRoutes[g_BerlinGateRouteIndex]);
    g_BerlinGateRouteIndex++;
}

Mission CreateCustomMission(string path)
{
    return new MissionServer();
}
