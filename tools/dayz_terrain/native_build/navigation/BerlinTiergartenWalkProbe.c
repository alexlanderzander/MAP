class BerlinTiergartenLeg
{
    string Name;
    int First;
    int Last;

    void BerlinTiergartenLeg(string name, int first, int last)
    {
        Name = name;
        First = first;
        Last = last;
    }
}

ref array<vector> g_BerlinTiergartenNodes = new array<vector>();
ref array<ref BerlinTiergartenLeg> g_BerlinTiergartenLegs = new array<ref BerlinTiergartenLeg>();

class BerlinTiergartenWalker
{
    protected ref BerlinTiergartenLeg m_Leg;
    protected PlayerBase m_Actor;
    protected vector m_Previous;
    protected int m_Next;
    protected int m_Direction;
    protected int m_Ticks;
    protected int m_OnFoot;
    protected int m_Stalled;
    protected float m_MaxStep;
    protected float m_MaxDrift;
    bool Finished;

    void Begin(BerlinTiergartenLeg leg)
    {
        m_Leg = leg;
        m_Direction = 1;
        if (leg.Last < leg.First)
            m_Direction = -1;
        m_Next = leg.First + m_Direction;
        vector start = g_BerlinTiergartenNodes[leg.First];
        start[1] = g_Game.SurfaceY(start[0], start[2]) + 0.05;
        m_Actor = PlayerBase.Cast(g_Game.CreatePlayer(null, "SurvivorM_Mirek", start, 0, "NONE"));
        if (!m_Actor)
        {
            Finish("SPAWN_FAILED");
            return;
        }
        m_Previous = m_Actor.GetPosition();
        if (FlatDistance(m_Previous, start) > 0.25)
        {
            Finish("WRONG_SPAWN");
            return;
        }
        RecordNode(leg.First, m_Previous);
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(Step, 100, true);
    }

    float FlatDistance(vector first, vector second)
    {
        first[1] = 0;
        second[1] = 0;
        return vector.Distance(first, second);
    }

    void RecordNode(int index, vector position)
    {
        Print(string.Format("[Berlin Tiergarten] NODE case=%1 index=%2 position=%3 tick=%4", m_Leg.Name, index, position, m_Ticks));
    }

    void Step()
    {
        m_Ticks++;
        if (!m_Actor || !m_Actor.IsAlive() || m_Ticks > 10000)
        {
            Finish("INCOMPLETE");
            return;
        }
        vector position = m_Actor.GetPosition();
        vector start = g_BerlinTiergartenNodes[m_Next - m_Direction];
        vector target = g_BerlinTiergartenNodes[m_Next];
        vector segment = target - start;
        segment[1] = 0;
        float distance = segment.Length();
        vector along = segment.Normalized();
        float projection = BerlinGateXZDot(position - start, along);
        if (projection < 0.0)
            projection = 0.0;
        if (projection > distance)
            projection = distance;
        float displacement = FlatDistance(position, m_Previous);
        m_MaxStep = Math.Max(m_MaxStep, displacement);
        m_MaxDrift = Math.Max(m_MaxDrift, FlatDistance(position, start + along * projection));
        float support = g_Game.SurfaceY(position[0], position[2]);
        bool lostSupport = Math.AbsFloat(position[1] - support) > 0.55;
        bool outsideCorridor = m_MaxStep > 0.85 || m_MaxDrift > 0.82;
        if (lostSupport || outsideCorridor || m_Actor.IsInWater() || m_Actor.IsInTransport())
        {
            Finish("LEFT_DRY_PATH");
            return;
        }
        if (m_Actor.GetCommand_Move())
            m_OnFoot++;
        if (displacement < 0.018)
            m_Stalled++;
        else
            m_Stalled = 0;
        m_Previous = position;
        if (m_Stalled > 45)
        {
            Finish("STALLED");
            return;
        }
        if (FlatDistance(position, target) < 0.40)
        {
            RecordNode(m_Next, position);
            if (m_Next == m_Leg.Last)
            {
                Finish("WALKED");
                return;
            }
            m_Next += m_Direction;
            target = g_BerlinTiergartenNodes[m_Next];
        }
        HumanInputController input = m_Actor.GetInputController();
        if (!input)
        {
            Finish("NO_INPUT_CONTROLLER");
            return;
        }
        vector heading = target - position;
        heading[1] = 0;
        m_Actor.SetDirection(heading.Normalized());
        input.OverrideMovementAngle(HumanInputControllerOverrideType.ENABLED, 0);
        input.OverrideMovementSpeed(HumanInputControllerOverrideType.ENABLED, 2.0);
    }

    void Finish(string outcome)
    {
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(Step);
        if (m_Actor)
            g_Game.ObjectDelete(m_Actor);
        string movement = string.Format("ticks=%1 onFoot=%2 maxStep=%3 maxDrift=%4 next=%5",
            m_Ticks, m_OnFoot, m_MaxStep, m_MaxDrift, m_Next);
        Print(string.Format("[Berlin Tiergarten] RESULT case=%1 outcome=%2 %3", m_Leg.Name, outcome, movement));
        Finished = true;
    }
}

ref BerlinGateWalker g_BerlinTiergartenWall;
ref BerlinGateRoute g_BerlinTiergartenWallRoute;
ref BerlinTiergartenWalker g_BerlinTiergartenActor;
int g_BerlinTiergartenLeg;

void BerlinTiergartenAdvance()
{
    if (!g_BerlinTiergartenWall.m_Finished)
        return;
    if (g_BerlinTiergartenActor && !g_BerlinTiergartenActor.Finished)
        return;
    if (g_BerlinTiergartenLeg == g_BerlinTiergartenLegs.Count())
    {
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(BerlinTiergartenAdvance);
        Print("[Berlin Tiergarten] PROBE_DONE");
        return;
    }
    g_BerlinTiergartenActor = new BerlinTiergartenWalker();
    g_BerlinTiergartenActor.Begin(g_BerlinTiergartenLegs[g_BerlinTiergartenLeg]);
    g_BerlinTiergartenLeg++;
}

void BerlinTiergartenStart(vector wallStart, vector wallEnd)
{
    foreach (int index, vector point : g_BerlinTiergartenNodes)
    {
        bool support = BerlinGateSurveyPoint(point);
        bool groundRay = BerlinGateGroundRay(point);
        Print(string.Format("[Berlin Tiergarten] GROUND index=%1 support=%2 ray=%3", index, support, groundRay));
    }
    bool geometry = BerlinGateKnownWall(wallStart, wallEnd, ObjIntersectGeom);
    bool fire = BerlinGateKnownWall(wallStart, wallEnd, ObjIntersectFire);
    Print(string.Format("[Berlin Tiergarten] WALL geometry=%1 fire=%2", geometry, fire));
    g_BerlinTiergartenWall = new BerlinGateWalker();
    g_BerlinTiergartenWallRoute = new BerlinGateRoute("tiergarten_wall", wallStart, wallEnd, 1.15, true);
    g_BerlinTiergartenWall.Begin(g_BerlinTiergartenWallRoute);
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinTiergartenAdvance, 500, true);
}
