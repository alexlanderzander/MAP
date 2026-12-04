// Separate server-only input for the staged stock Sarka diagnostic.
class RiffyDistrictWaypoint
{
    float station;
    ref array<float> xyz;

    vector Position()
    {
        return Vector(xyz[0], xyz[1], xyz[2]);
    }
}

class RiffyDistrictLeg
{
    string id;
    ref array<ref RiffyDistrictWaypoint> path;
    ref array<float> spawn;
    float start;
    float stop;
    float centreGuard;
}

class RiffyDistrictPlan
{
    string format;
    ref array<ref RiffyDistrictLeg> legs;
}

modded class Hatchback_02
{
    protected ref RiffyDistrictLeg m_RiffyDistrictLeg;
    protected bool m_RiffyDistrictRunning;
    protected bool m_RiffyDistrictLost;
    protected bool m_RiffyDistrictFinishing;
    protected bool m_RiffyDistrictOutside;
    protected int m_RiffyDistrictTicks;
    protected int m_RiffyDistrictSegment;
    protected float m_RiffyDistrictStation;
    protected float m_RiffyDistrictInGearSeconds;
    protected float m_RiffyDistrictThrottle;

    bool RiffyDistrictOwnsSimulation()
    {
#ifdef FEATURE_NETWORK_RECONCILIATION
        if (!IsAuthority() || !IsAuthorityOwner() || GetOwnerIdentity())
            return false;
#else
        return false;
#endif
        return !CrewDriver();
    }

    void RiffyDistrictArm(RiffyDistrictLeg leg)
    {
        m_RiffyDistrictLeg = leg;
        m_RiffyDistrictStation = leg.start;
        SetBrakesActivateWithoutDriver(false);
    }

    void RiffyDistrictDrive()
    {
        m_RiffyDistrictRunning = true;
    }

    void RiffyDistrictForgetRoute()
    {
        RiffyDistrictHold(CarGear.NEUTRAL);
        m_RiffyDistrictLeg = null;
    }

    bool RiffyDistrictLost()
    {
        return m_RiffyDistrictLost;
    }

    bool RiffyDistrictOutside()
    {
        return m_RiffyDistrictOutside;
    }

    bool RiffyDistrictFinishing()
    {
        return m_RiffyDistrictFinishing;
    }

    int RiffyDistrictTicks()
    {
        return m_RiffyDistrictTicks;
    }

    float RiffyDistrictStation()
    {
        return m_RiffyDistrictStation;
    }

    vector RiffyDistrictPointAt(float station)
    {
        array<ref RiffyDistrictWaypoint> path = m_RiffyDistrictLeg.path;
        int last = path.Count() - 1;
        if (station <= path[0].station)
            return path[0].Position();
        for (int i = m_RiffyDistrictSegment; i < last; i++)
        {
            RiffyDistrictWaypoint a = path[i];
            RiffyDistrictWaypoint b = path[i + 1];
            if (station >= a.station && station <= b.station)
            {
                float f = (station - a.station) / (b.station - a.station);
                return a.Position() + (b.Position() - a.Position()) * f;
            }
        }
        return path[last].Position();
    }

    bool RiffyDistrictUpdatePath(vector position)
    {
        array<ref RiffyDistrictWaypoint> path = m_RiffyDistrictLeg.path;
        float best = 1000000.0;
        float bestStation = m_RiffyDistrictStation;
        int bestSegment = m_RiffyDistrictSegment;
        int first = m_RiffyDistrictSegment;
        while (first > 0 && path[first].station >= m_RiffyDistrictStation - 2.0)
            first--;
        for (int i = first; i < path.Count() - 1; i++)
        {
            RiffyDistrictWaypoint a = path[i];
            RiffyDistrictWaypoint b = path[i + 1];
            if (a.station > m_RiffyDistrictStation + 4.0)
                break;
            vector delta = position - a.Position();
            vector axis = b.Position() - a.Position();
            delta[1] = 0.0;
            axis[1] = 0.0;
            float sq = vector.Dot(axis, axis);
            if (sq < 0.000001)
                continue;
            float fraction = Math.Clamp(vector.Dot(delta, axis) / sq, 0.0, 1.0);
            vector side = delta - axis * fraction;
            float distance = vector.Dot(side, side);
            if (distance < best)
            {
                best = distance;
                bestSegment = i;
                bestStation = a.station + (b.station - a.station) * fraction;
            }
        }
        float guard = m_RiffyDistrictLeg.centreGuard;
        float guardSquared = guard * guard;
        if (best > guardSquared)
            return false;
        if (bestStation + 1.0 < m_RiffyDistrictStation)
            return false;
        if (bestStation > m_RiffyDistrictStation + 2.5)
            return false;
        m_RiffyDistrictStation = bestStation;
        m_RiffyDistrictSegment = bestSegment;
        return true;
    }

    // Keep the stock authority, gear and power sequence of the Heerstraße input hook.
    void RiffyDistrictHold(int gear)
    {
        if (GetGear() != gear)
            ShiftTo(gear);
        SetClutch(1.0);
        SetThrottle(0.0);
        SetBrake(1.0);
        SetHandbrake(0.0);
        SetSteering(0.0);
        m_RiffyDistrictThrottle = 0.0;
    }

    override void OnInput(float dt)
    {
        super.OnInput(dt);
        if (!g_Game.IsDedicatedServer() || !m_RiffyDistrictLeg)
            return;
        m_RiffyDistrictTicks++;
        if (!RiffyDistrictOwnsSimulation())
        {
            m_RiffyDistrictLost = true;
            return;
        }
        if (!m_RiffyDistrictRunning)
        {
            RiffyDistrictHold(CarGear.NEUTRAL);
            return;
        }
        if (GetCurrentGear() != CarGear.FIRST)
        {
            RiffyDistrictHold(CarGear.FIRST);
            return;
        }

        vector position = GetPosition();
        if (!RiffyDistrictUpdatePath(position))
        {
            m_RiffyDistrictOutside = true;
            RiffyDistrictHold(CarGear.FIRST);
            return;
        }
        float remaining = m_RiffyDistrictLeg.stop - m_RiffyDistrictStation;
        float speed = GetSpeedometerAbsolute();
        float lookAhead = Math.Clamp(3.75 + speed * 0.26, 4.0, 9.0);
        float finalStation = m_RiffyDistrictLeg.path[m_RiffyDistrictLeg.path.Count() - 1].station;
        float aimStation = Math.Min(finalStation, m_RiffyDistrictStation + lookAhead);
        vector aim = RiffyDistrictPointAt(aimStation) - position;
        aim[1] = 0.0;
        vector forward = GetDirection();
        forward[1] = 0.0;
        forward.Normalize();
        vector right = Vector(forward[2], 0.0, -forward[0]);
        float steer;
        if (aim.Length() > 0.05)
        {
            aim.Normalize();
            float error = Math.Atan2(vector.Dot(aim, right), vector.Dot(aim, forward));
            steer = Math.Clamp(error * 1.6, -0.32, 0.32);
        }

        if (remaining <= 0.55 || m_RiffyDistrictFinishing)
        {
            m_RiffyDistrictFinishing = true;
            SetThrottle(0.0);
            SetClutch(1.0);
            SetBrake(0.78);
            SetHandbrake(0.0);
            SetSteering(steer);
            return;
        }

        m_RiffyDistrictInGearSeconds += dt;
        float targetSpeed = Math.Min(14.0, 3.6 * Math.Sqrt(Math.Max(0.1, 2.10 * (remaining - 0.40))));
        float clutch = Math.Clamp(1.0 - m_RiffyDistrictInGearSeconds / 0.9, 0.0, 1.0);
        float throttle = Math.Clamp(0.14 + (targetSpeed - speed) * 0.046, 0.0, 0.40);
        float brake = 0.0;
        if (speed > targetSpeed + 1.4)
        {
            throttle = 0.0;
            brake = Math.Clamp((speed - targetSpeed) * 0.105, 0.12, 0.42);
        }
        if (speed > 23.0)
        {
            throttle = 0.0;
            brake = 0.70;
        }
        m_RiffyDistrictThrottle = Math.Min(throttle, m_RiffyDistrictThrottle + 0.26 * dt);
        SetThrottle(m_RiffyDistrictThrottle);
        SetClutch(clutch);
        SetBrake(brake);
        SetHandbrake(0.0);
        SetSteering(steer);
    }
}
