class BerlinDistrictVehicleProbe
{
    protected ref RiffyDistrictPlan m_Plan;
    protected Hatchback_02 m_Car;
    protected int m_Leg;
    protected int m_Warmup;
    protected int m_Ignition;
    protected int m_Tick;
    protected int m_StopTicks;
    protected int m_MissingTicks;
    protected int m_LastHook;
    protected int m_StalledTicks;
    protected float m_LastStation;

    void Begin()
    {
        string error;
        if (!JsonFileLoader<RiffyDistrictPlan>.LoadFile("$mission:drive-controls.json", m_Plan, error)
            || !m_Plan || m_Plan.format != "riffy-berlin-district-waypoint-engine-input-1"
            || !m_Plan.legs || m_Plan.legs.Count() != 4)
        {
            Print("[Berlin District Drive] INVALID_PLAN " + error);
            return;
        }
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(StartLeg, 100, false);
    }

    void StartLeg()
    {
        if (m_Leg >= m_Plan.legs.Count())
        {
            Print("[Berlin District Drive] PROBE_DONE");
            return;
        }
        RiffyDistrictLeg leg = m_Plan.legs[m_Leg];
        if (!leg || !leg.path || leg.path.Count() < 30 || !leg.spawn || leg.spawn.Count() != 3)
        {
            Print("[Berlin District Drive] INVALID_PLAN invalid waypoint list");
            return;
        }
        m_Warmup = 0;
        m_Ignition = 0;
        m_Tick = 0;
        m_StopTicks = 0;
        m_MissingTicks = 0;
        m_StalledTicks = 0;
        m_LastStation = leg.start;
        bool groundPassed = true;
        for (int i = 0; i < leg.path.Count(); i++)
        {
            vector sample = leg.path[i].Position();
            float actual = g_Game.SurfaceY(sample[0], sample[2]);
            Print(string.Format("[Berlin District Drive] GROUND id=%1 i=%2 y=%3", leg.id, i, actual));
            if (Math.AbsFloat(actual - sample[1]) > 0.085)
                groundPassed = false;
        }
        if (!groundPassed)
        {
            Finish("HELD_TERRAIN_SUPPORT");
            return;
        }
        vector spawnPos = Vector(leg.spawn[0], leg.spawn[1], leg.spawn[2]);
        m_Car = Hatchback_02.Cast(g_Game.CreateObjectEx("Hatchback_02", spawnPos + "0 0.2 0",
            ECE_KEEPHEIGHT | ECE_NOLIFETIME | ECE_CREATEPHYSICS));
        if (!m_Car)
        {
            Finish("HELD_STOCK_CAR_NOT_CREATED");
            return;
        }
        m_Car.RiffyDistrictArm(leg);
        vector direction = m_Car.RiffyDistrictPointAt(leg.start + 4.0) - spawnPos;
        direction[1] = 0.0;
        m_Car.SetOrientation(direction.Normalized().VectorToAngles());
        m_Car.OnDebugSpawn();
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(WaitForSettledCar, 100, true);
    }

    int LoadedWheels()
    {
        int loaded;
        for (int wheel = 0; wheel < m_Car.WheelCount(); wheel++)
        {
            if (m_Car.WheelHasContact(wheel))
                loaded++;
        }
        return loaded;
    }

    void WaitForSettledCar()
    {
        m_Warmup++;
        if (!m_Car || m_Warmup > 100)
        {
            Finish("HELD_STOCK_CAR_WOULD_NOT_SETTLE");
            return;
        }
        if (m_Car.RiffyDistrictLost())
        {
            Finish("HELD_LOST_AUTHORITY");
            return;
        }
        int hook = m_Car.RiffyDistrictTicks();
        if (m_Warmup > 35 && hook == 0)
        {
            Finish("HELD_NATIVE_INPUT_HOOK_NEVER_RAN");
            return;
        }
        if (m_Warmup < 25 || hook < 20 || LoadedWheels() < 4 || m_Car.WheelCount() != 4
            || m_Car.GetCurrentGear() != m_Car.GetNeutralGear() || m_Car.GetSpeedometerAbsolute() > 0.25)
            return;
        if (!m_Car.RiffyDistrictOwnsSimulation())
        {
            Finish("HELD_NO_STOCK_SIMULATION_AUTHORITY");
            return;
        }
        if (m_Ignition == 0)
        {
            int requirements = m_Car.CheckOperationalRequirements();
            float fuel = m_Car.GetFluidFraction(CarFluid.FUEL);
            bool battery = m_Car.GetBattery() != null;
            bool igniter = m_Car.FindAttachmentBySlotName("SparkPlug") != null;
            Print(string.Format("[Berlin District Drive] IGNITION id=%1 requirements=%2 fuel=%3 battery=%4 igniter=%5",
                m_Plan.legs[m_Leg].id, requirements, fuel, battery, igniter));
            if (requirements != ECarOperationalState.OK)
            {
                Finish("HELD_ENGINE_REQUIREMENTS_NOT_MET");
                return;
            }
            m_Ignition = m_Warmup;
            m_Car.EngineStart();
            return;
        }
        if (!m_Car.EngineIsOn())
        {
            if (m_Warmup - m_Ignition > 15)
                Finish("HELD_ENGINE_WOULD_NOT_START");
            return;
        }
        if (Math.AbsFloat(m_Car.EngineGetRPM() - m_Car.EngineGetRPMIdle()) > 120)
            return;
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(WaitForSettledCar);
        m_LastHook = hook;
        Print(string.Format("[Berlin District Drive] START id=%1 hook=%2 wheels=%3 rpm=%4 idle=%5",
            m_Plan.legs[m_Leg].id, hook, LoadedWheels(), m_Car.EngineGetRPM(), m_Car.EngineGetRPMIdle()));
        m_Car.RiffyDistrictDrive();
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(StepDrive, 100, true);
    }

    void StepDrive()
    {
        m_Tick++;
        if (!m_Car || m_Tick > 1550)
        {
            Finish("HELD_DID_NOT_FINISH");
            return;
        }
        if (!m_Car.RiffyDistrictOwnsSimulation() || m_Car.RiffyDistrictLost() || !m_Car.EngineIsOn())
        {
            Finish("HELD_LOST_NATIVE_POWER_OR_AUTHORITY");
            return;
        }
        if (m_Car.RiffyDistrictOutside())
        {
            Finish("HELD_MISSED_SAFE_WAYPOINT_CORRIDOR");
            return;
        }
        int hook = m_Car.RiffyDistrictTicks();
        if (hook <= m_LastHook)
            m_MissingTicks++;
        else
            m_MissingTicks = 0;
        m_LastHook = hook;
        if (m_MissingTicks > 10)
        {
            Finish("HELD_NATIVE_INPUT_HOOK_STOPPED");
            return;
        }
        string id = m_Plan.legs[m_Leg].id;
        float speed = m_Car.GetSpeedometerAbsolute();
        float station = m_Car.RiffyDistrictStation();
        int loaded = LoadedWheels();
        vector mat[4];
        m_Car.GetTransform(mat);
        string pose = string.Format("right=%1 up=%2 forward=%3 position=%4", mat[0], mat[1], mat[2], mat[3]);
        string state = string.Format("hook=%1 speed=%2 gear=%3 throttle=%4 rpm=%5 idle=%6 brake=%7",
            hook, speed, m_Car.GetCurrentGear(), m_Car.GetThrottle(), m_Car.EngineGetRPM(),
            m_Car.EngineGetRPMIdle(), m_Car.GetBrake());
        string traction = string.Format("handbrake=%1 steer=%2 frontL=%3 frontR=%4",
            m_Car.GetHandbrake(), m_Car.GetSteering(), m_Car.WheelGetAngularVelocity(0), m_Car.WheelGetAngularVelocity(1));
        Print(string.Format("[Berlin District Drive] TICK id=%1 i=%2 station=%3 wheels=%4 %5 %6 %7",
            id, m_Tick, station, loaded, pose, state, traction));
        for (int wheel = 0; wheel < m_Car.WheelCount(); wheel++)
        {
            if (m_Car.WheelHasContact(wheel))
            {
                vector point = m_Car.WheelGetContactPosition(wheel);
                float y = g_Game.SurfaceY(point[0], point[2]);
                Print(string.Format("[Berlin District Drive] WHEEL id=%1 i=%2 n=%3 xyz=%4 terrain=%5",
                    id, m_Tick, wheel, point, y));
            }
        }
        if (speed > 24.0)
        {
            Finish("HELD_OVERSPEED");
            return;
        }
        if (station < m_LastStation + 0.02)
            m_StalledTicks++;
        else
            m_StalledTicks = 0;
        m_LastStation = station;
        if (!m_Car.RiffyDistrictFinishing())
        {
            if (m_StalledTicks > 85)
                Finish("HELD_NO_SUSTAINED_STOCK_MOTION");
            return;
        }
        if (speed < 0.6 && loaded >= 3 && m_Car.GetBrake() >= 0.70 && station >= m_Plan.legs[m_Leg].stop - 0.8)
            m_StopTicks++;
        else
            m_StopTicks = 0;
        if (m_StopTicks >= 5)
            Finish("REPORTED_TRAVERSED");
    }

    void Finish(string outcome)
    {
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(WaitForSettledCar);
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(StepDrive);
        if (m_Car)
        {
            m_Car.RiffyDistrictForgetRoute();
            m_Car.EngineStop();
            g_Game.ObjectDelete(m_Car);
            m_Car = null;
        }
        Print(string.Format("[Berlin District Drive] RESULT id=%1 outcome=%2", m_Plan.legs[m_Leg].id, outcome));
        m_Leg++;
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(StartLeg, 1200, false);
    }
}

ref BerlinDistrictVehicleProbe RiffyDistrictDrive;

void main()
{
    string name = g_Game.GetWorldName();
    name.ToLower();
    World world = g_Game.GetWorld();
    if (!world || name != "berlinfull" || world.GetWorldSize() != 49152)
    {
        Print("[Berlin District Drive] INVALID_PLAN wrong world");
        return;
    }
    Print("[Berlin District Drive] HEADER terrain=__RIFFY_BOUND_TERRAIN_SHA256__");
    RiffyDistrictDrive = new BerlinDistrictVehicleProbe();
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(RiffyDistrictDrive.Begin, 1000, false);
}

Mission CreateCustomMission(string path)
{
    return new MissionServer();
}
