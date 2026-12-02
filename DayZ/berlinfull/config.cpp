class CfgPatches
{
    class Riffy_BerlinFull
    {
        units[] = {};
        weapons[] = {};
        requiredVersion = 0.1;
        requiredAddons[] = {"DZ_Data"};
    };
};

class CfgMissions
{
    class Cutscenes
    {
        class BerlinFullMenu
        {
            directory = "\intro.berlinfull";
        };
    };
};

class CfgWorlds
{
    class CAWorld;
    class berlinfull: CAWorld
    {
        description = "Berlin";
        worldName = "riffy\berlinfull\berlinfull.wrp";
        cutscenes[] = {"BerlinFullMenu"};
        ceFiles = "riffy\berlinfull\ce";
        longitude = 13.40;
        latitude = -52.52;
        centerPosition[] = {24576, 24576, 100};
        startTime = "11:30";
        startDate = "15/09/2018";
        clutterGrid = 1.0;
        clutterDist = 125;
        noDetailDist = 65;
        fullDetailDist = 10;

        class UsedTerrainMaterials
        {
            material1 = "DZ\surfaces\data\terrain\cp_grass.rvmat";
            material2 = "DZ\surfaces\data\terrain\cp_conifer_common1.rvmat";
            material3 = "DZ\surfaces\data\terrain\cp_concrete1.rvmat";
            material4 = "DZ\surfaces\data\terrain\cp_gravel.rvmat";
        };

        class OutsideTerrain
        {
            enableTerrainSynth = 0;
        };

        class Names
        {
            #include "cfgNames.hpp"
        };

        class Grid
        {
            offsetX = 0;
            offsetY = 0;
            class Zoom1
            {
                zoomMax = 0.15;
                format = "XY";
                formatX = "000";
                formatY = "000";
                stepX = 100;
                stepY = 100;
            };
            class Zoom2
            {
                zoomMax = 1;
                format = "XY";
                formatX = "00";
                formatY = "00";
                stepX = 1000;
                stepY = 1000;
            };
            class Zoom3
            {
                zoomMax = 1e30;
                format = "XY";
                formatX = "0";
                formatY = "0";
                stepX = 10000;
                stepY = 10000;
            };
        };

        mapDisplayNameKey = "Berlin";
        mapDescriptionKey = "Berlin and its twelve districts";
        mapTextureClosed = "dz\gear\navigation\data\map_chernarus_co.paa";
        mapTextureOpened = "dz\structures\signs\tourist\data\karta_co.paa";
        mapTextureLegend = "dz\structures\signs\tourist\data\karta_side_co.paa";
        userMapPath = "dz\gear\navigation\data\usermap";
    };
};

class CfgWorldList
{
    class berlinfull {};
};
