// Append the generated route table to use this in a fresh Berlin mission.
// The harness changes neither facing doors nor Central Economy.
float BerlinSignedPathProbe_XZDistance(vector a, vector b)
{
    float dx = a[0] - b[0];
    float dz = a[2] - b[2];
    return Math.Sqrt(dx * dx + dz * dz);
}

bool BerlinSignedPathProbe_Portal(TVectorArray path, vector threshold, vector inward, float width, int direction)
{
    for (int i = 1; i < path.Count(); i++)
    {
        vector a = path[i - 1] - threshold;
        vector b = path[i] - threshold;
        float qa = (a[0] * inward[0] + a[2] * inward[2]) * direction;
        float qb = (b[0] * inward[0] + b[2] * inward[2]) * direction;
        if (qa > 0.001 || qb < -0.001 || qb - qa < 0.002)
            continue;
        float t = Math.Clamp(-qa / (qb - qa), 0.0, 1.0);
        vector crossing = a + (b - a) * t;
        float lateral = crossing[0] * inward[2] - crossing[2] * inward[0];
        if (Math.AbsFloat(lateral) <= width * 0.5 && Math.AbsFloat(crossing[1]) <= 0.35)
            return true;
    }
    return false;
}

bool BerlinSignedPathProbe_Endpoint(AIWorld ai, PGFilter filter, vector requested, out vector sampled)
{
    if (!ai.SampleNavmeshPosition(requested, 0.5, filter, sampled))
        return false;
    return BerlinSignedPathProbe_XZDistance(requested, sampled) <= 0.5 && Math.AbsFloat(sampled[1] - requested[1]) <= 0.35;
}

void BerlinSignedPathProbe_Route(AIWorld ai, PGFilter filter, string id, string route, vector start, vector finish, vector threshold, vector inward, float width, int direction)
{
    vector source;
    vector target;
    if (!BerlinSignedPathProbe_Endpoint(ai, filter, start, source) || !BerlinSignedPathProbe_Endpoint(ai, filter, finish, target))
    {
        Print(string.Format("[Berlin Signed Nav] id=%1 route=%2 result=NO_MATCHING_POLYGON from=%3 to=%4", id, route, start, finish));
        return;
    }
    TVectorArray points = new TVectorArray();
    if (!ai.FindPath(source, target, filter, points) || points.Count() < 2)
    {
        Print(string.Format("[Berlin Signed Nav] id=%1 route=%2 result=NO_COMPLETE_PATH from=%3 to=%4", id, route, source, target));
        return;
    }
    vector endpoint = points[points.Count() - 1];
    bool reached = BerlinSignedPathProbe_XZDistance(endpoint, target) <= 0.5 && Math.AbsFloat(endpoint[1] - target[1]) <= 0.35;
    bool portal = direction == 0 || BerlinSignedPathProbe_Portal(points, threshold, inward, width, direction);
    if (!reached || !portal)
    {
        Print(string.Format("[Berlin Signed Nav] id=%1 route=%2 result=INCOMPLETE reached=%3 portal=%4 endpoint=%5", id, route, reached, portal, endpoint));
        return;
    }
    Print(string.Format("[Berlin Signed Nav] id=%1 route=%2 result=PASS points=%3 from=%4 to=%5", id, route, points.Count(), source, target));
}

void BerlinSignedPathProbe_Case(AIWorld ai, PGFilter filter, string id, vector exterior, vector threshold, vector inward, float width, vector inside, vector floor)
{
    BerlinSignedPathProbe_Route(ai, filter, id, "ingress", exterior, inside, threshold, inward, width, 1);
    BerlinSignedPathProbe_Route(ai, filter, id, "egress", inside, exterior, threshold, inward, width, -1);
    if (BerlinSignedPathProbe_XZDistance(inside, floor) > 0.55 || Math.AbsFloat(inside[1] - floor[1]) > 0.35)
        BerlinSignedPathProbe_Route(ai, filter, id, "inside-floor", inside, floor, threshold, inward, width, 0);
    else
        Print(string.Format("[Berlin Signed Nav] id=%1 route=inside-floor result=SAME_SOURCE_FLOOR", id));
}

PGFilter BerlinSignedPathProbe_Filter()
{
    PGFilter filter = new PGFilter();
    filter.SetFlags(PGPolyFlags.WALK | PGPolyFlags.INSIDE | PGPolyFlags.DOOR,
        PGPolyFlags.DISABLED | PGPolyFlags.UNREACHABLE | PGPolyFlags.SWIM | PGPolyFlags.SWIM_SEA | PGPolyFlags.SPECIAL, 0);
    return filter;
}
