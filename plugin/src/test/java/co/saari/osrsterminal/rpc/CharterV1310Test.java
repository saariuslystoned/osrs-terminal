package co.saari.osrsterminal.rpc;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.awt.Rectangle;
import java.lang.reflect.Proxy;
import java.util.Arrays;
import java.util.Collections;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import net.runelite.api.Client;
import net.runelite.api.GameObject;
import net.runelite.api.GameState;
import net.runelite.api.IndexedObjectSet;
import net.runelite.api.NPC;
import net.runelite.api.Player;
import net.runelite.api.Scene;
import net.runelite.api.Tile;
import net.runelite.api.World;
import net.runelite.api.WorldType;
import net.runelite.api.WorldView;
import net.runelite.api.coords.LocalPoint;
import net.runelite.api.coords.WorldPoint;
import net.runelite.api.gameval.VarbitID;
import net.runelite.api.widgets.ComponentID;
import net.runelite.api.widgets.Widget;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Charter v13.10 unit tests covering:
 * - Bug 1: fail-closed {@code safe_poh} sanctuary gate
 * - Bug 3A: PoH House Board 1-to-1 Y-band alignment, Refresh/Visit-Last exclusion, scroll clipping, and tier decoding
 * - Bug 3B: World Switcher authoritative {@code client.getWorldList()} metadata & unknown/offline fail-closed behavior
 * - Bug 3C: Group 193 ({@code DIALOG_SPRITE}) explicit confirmation buttons, please_wait, continue, and fail-closed fallback
 */
class CharterV1310Test
{
    // =========================================================================
    // Helpers
    // =========================================================================

    private static int encodeChunk(int templatePlane, int templateX, int templateY, int rotation)
    {
        return ((templatePlane & 3) << 24)
            | (((templateX / 8) & 0x3FF) << 14)
            | (((templateY / 8) & 0x7FF) << 3)
            | ((rotation & 3) << 1);
    }

    private static int[][][] emptyChunks()
    {
        int[][][] chunks = new int[4][13][13];
        for (int p = 0; p < 4; p++)
        {
            for (int x = 0; x < 13; x++)
            {
                Arrays.fill(chunks[p][x], -1);
            }
        }
        return chunks;
    }

    private static GameObject proxyGameObject(int id)
    {
        return (GameObject) Proxy.newProxyInstance(
            GameObject.class.getClassLoader(),
            new Class<?>[]{GameObject.class},
            (p, m, a) -> "getId".equals(m.getName()) ? id : defaultValue(m.getReturnType())
        );
    }

    private static Tile proxyTile(int... gameObjectIds)
    {
        GameObject[] gos = new GameObject[gameObjectIds.length];
        for (int i = 0; i < gameObjectIds.length; i++)
        {
            gos[i] = proxyGameObject(gameObjectIds[i]);
        }
        return (Tile) Proxy.newProxyInstance(
            Tile.class.getClassLoader(),
            new Class<?>[]{Tile.class},
            (p, m, a) -> "getGameObjects".equals(m.getName()) ? gos : defaultValue(m.getReturnType())
        );
    }

    private static NPC proxyNpc(int id, String name, int combatLevel)
    {
        return (NPC) Proxy.newProxyInstance(
            NPC.class.getClassLoader(),
            new Class<?>[]{NPC.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return id;
                    case "getName": return name;
                    case "getCombatLevel": return combatLevel;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    @SuppressWarnings("unchecked")
    private static IndexedObjectSet<NPC> proxyNpcSet(List<NPC> npcs)
    {
        return (IndexedObjectSet<NPC>) Proxy.newProxyInstance(
            IndexedObjectSet.class.getClassLoader(),
            new Class<?>[]{IndexedObjectSet.class},
            (p, m, a) -> {
                if ("iterator".equals(m.getName()))
                {
                    return npcs.iterator();
                }
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static Client proxyPohClient(
        GameState gameState,
        boolean instanced,
        int[][][] chunks,
        int plane,
        int sceneX,
        int sceneY,
        Tile[][][] tiles,
        List<NPC> npcs,
        int pvpVarbit)
    {
        Scene scene = (Scene) Proxy.newProxyInstance(
            Scene.class.getClassLoader(),
            new Class<?>[]{Scene.class},
            (p, m, a) -> "getTiles".equals(m.getName()) ? tiles : defaultValue(m.getReturnType())
        );

        IndexedObjectSet<NPC> npcSet = proxyNpcSet(npcs != null ? npcs : Collections.emptyList());

        WorldView view = (WorldView) Proxy.newProxyInstance(
            WorldView.class.getClassLoader(),
            new Class<?>[]{WorldView.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getPlane": return plane;
                    case "getBaseX": return 4000;
                    case "getBaseY": return 4000;
                    case "getScene": return scene;
                    case "npcs": return npcSet;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        LocalPoint lp = new LocalPoint((sceneX << 7) + 64, (sceneY << 7) + 64);
        WorldPoint wp = new WorldPoint(4000 + sceneX, 4000 + sceneY, plane);

        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getLocalLocation": return lp;
                    case "getWorldLocation": return wp;
                    case "getWorldView": return view;
                    case "getAnimation": return -1;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        return (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return gameState;
                    case "getTickCount": return 500;
                    case "getWorld": return 330;
                    case "isInInstancedRegion": return instanced;
                    case "getInstanceTemplateChunks": return chunks;
                    case "getLocalPlayer": return local;
                    case "getTopLevelWorldView": return view;
                    case "getWorldView": return view;
                    case "getPlane": return plane;
                    case "getBaseX": return 4000;
                    case "getBaseY": return 4000;
                    case "getVarbitValue":
                        return ((Integer) a[0]) == VarbitID.PVP_AREA_CLIENT ? pvpVarbit : 0;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Widget proxyWidget(
        int id,
        String text,
        String name,
        String[] actions,
        Rectangle bounds,
        boolean hidden,
        boolean hasListener,
        int scrollY,
        int scrollHeight,
        Widget parent,
        Widget[] dynamicChildren,
        Widget[] staticChildren)
    {
        return (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return id;
                    case "getText": return text;
                    case "getName": return name;
                    case "getActions": return actions;
                    case "getBounds": return bounds;
                    case "isHidden": return hidden;
                    case "hasListener": return hasListener;
                    case "getScrollY": return scrollY;
                    case "getScrollHeight": return scrollHeight;
                    case "getParent": return parent;
                    case "getDynamicChildren": return dynamicChildren;
                    case "getStaticChildren": return staticChildren;
                    case "getChildren": return dynamicChildren != null ? dynamicChildren : staticChildren;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static World proxyWorld(int id, EnumSet<WorldType> types, int players, String activity)
    {
        return (World) Proxy.newProxyInstance(
            World.class.getClassLoader(),
            new Class<?>[]{World.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return id;
                    case "getTypes": return types;
                    case "getPlayerCount": return players;
                    case "getActivity": return activity;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Client proxyUiClient(int world, Map<String, Widget> byGroup, Map<Integer, Widget> byComp, World[] worldList)
    {
        return (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 2000;
                    case "getWorld": return world;
                    case "getWorldList": return worldList;
                    case "getWidget":
                        if (a.length == 1 && a[0] instanceof Integer) return byComp.get(a[0]);
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer)
                        {
                            return byGroup.get(a[0] + ":" + a[1]);
                        }
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Object defaultValue(Class<?> t)
    {
        if (!t.isPrimitive()) return null;
        if (t == boolean.class) return false;
        if (t == byte.class) return (byte) 0;
        if (t == short.class) return (short) 0;
        if (t == int.class) return 0;
        if (t == long.class) return 0L;
        if (t == float.class) return 0f;
        if (t == double.class) return 0d;
        if (t == char.class) return '\0';
        return null;
    }

    // =========================================================================
    // Bug 1: safe_poh Sanctuary Gate
    // =========================================================================

    @Test
    void safePohAcceptsAllSixVerifiedSanctuaryRoomsWithFixturesAndEmitsOnSnapshot()
    {
        int[][] allowedRooms = new int[][]{
            {1856, 5704, 4525},   // Garden + Exit Portal
            {1872, 5704, 4525},   // Formal Garden + Exit Portal
            {1872, 5712, 29241},  // Superior Garden + Ornate Rejuvenation Pool
            {1864, 5728, 29156},  // Achievement Gallery + Ornate Jewellery Box
            {1880, 5720, 33354},  // Portal Nexus + Portal Nexus
            {1864, 5736, 13615},  // Portal Chamber + Portal
        };

        for (int[] spec : allowedRooms)
        {
            int[][][] chunks = emptyChunks();
            // Player stands in chunk (6, 6) => sceneX=52, sceneY=52
            chunks[0][6][6] = encodeChunk(0, spec[0], spec[1], 0);
            // Adjacent canonical POH room chunk (Garden)
            chunks[0][6][7] = encodeChunk(0, 1856, 5704, 1);

            Tile[][][] tiles = new Tile[4][104][104];
            // Put fixture inside current chunk (6*8..6*8+7 = 48..55)
            tiles[0][50][50] = proxyTile(spec[2]);

            // Non-combat Butler (combatLevel == 0) is allowed
            NPC butler = proxyNpc(227, "Demon butler", 0);

            Client client = proxyPohClient(
                GameState.LOGGED_IN, true, chunks, 0, 52, 52, tiles,
                Collections.singletonList(butler), 0
            );
            assertTrue(SnapshotBuilder.computeSafePoh(client, false, false),
                "Expected safe_poh=true for room (" + spec[0] + "," + spec[1] + ") with fixture " + spec[2]);

            JsonObject snap = SnapshotBuilder.buildSnapshot(client, SnapshotBuilder.RuntimeState.EMPTY);
            assertTrue(snap.get("safe_poh").getAsBoolean(),
                "buildSnapshot must emit safe_poh=true for room (" + spec[0] + "," + spec[1] + ")");
        }

        // Also verify secondary sanctuary fixture IDs (49993 pool variant, 31924 jewellery box variant)
        assertTrue(SnapshotBuilder.isPohSanctuaryFixtureId(49993));
        assertTrue(SnapshotBuilder.isPohSanctuaryFixtureId(31924));
        assertTrue(SnapshotBuilder.isPohSanctuaryFixtureId(29237));
        assertTrue(SnapshotBuilder.isPohSanctuaryFixtureId(33410));
        assertTrue(SnapshotBuilder.isPohSanctuaryFixtureId(13635));
    }

    @Test
    void safePohFailsClosedOnHazardsCombatRoomsDungeonNonPohChunksPvpCombatNpcsAndMissingFixtures()
    {
        // Base valid Superior Garden setup at chunk (6,6), scene (52,52)
        int[][][] validChunks = emptyChunks();
        validChunks[0][6][6] = encodeChunk(0, 1872, 5712, 0);
        Tile[][][] validTiles = new Tile[4][104][104];
        validTiles[0][50][50] = proxyTile(29241); // Ornate Pool

        // 1. Not logged in / null client / not instanced / null chunks
        assertFalse(SnapshotBuilder.computeSafePoh(null, false, false));
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGIN_SCREEN, true, validChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, false, validChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, null, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));

        // 2. Player chunk is -1 (unmapped void)
        int[][][] unmappedChunks = emptyChunks();
        unmappedChunks[0][6][7] = encodeChunk(0, 1872, 5712, 0);
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, unmappedChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));

        // 3. Combat Room (not in 6-room sanctuary allowlist, even though region is 7513!)
        int[][][] combatRoomChunks = emptyChunks();
        combatRoomChunks[0][6][6] = encodeChunk(0, 1880, 5704, 0); // Combat Room
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, combatRoomChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));

        // 4. Dungeon / non-surface template plane (tp == 1 or tp == 2)
        int[][][] dungeonChunks = emptyChunks();
        dungeonChunks[0][6][6] = encodeChunk(1, 1872, 5712, 0);
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, dungeonChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));

        // 5. Non-POH template chunk mixed onto same plane (e.g., Lumbridge/Boss instance region 12850)
        int[][][] mixedChunks = emptyChunks();
        mixedChunks[0][6][6] = encodeChunk(0, 1872, 5712, 0);
        mixedChunks[0][1][1] = encodeChunk(0, 3200, 3200, 0); // region 12850 != {7513,7514,7769,7770}
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, mixedChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0),
            false, false));

        // 6. Missing sanctuary fixture in current 8x8 chunk (fixture only in adjacent chunk at x=56)
        Tile[][][] noFixtureTiles = new Tile[4][104][104];
        noFixtureTiles[0][56][50] = proxyTile(29241); // adjacent chunk (7,6), NOT current chunk (6,6)
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, noFixtureTiles, Collections.emptyList(), 0),
            false, false));

        // 7. Hazard IDs: Boxing Ring (13126), Fencing Ring (13134), Combat Ring (13137)
        for (int hazardId : new int[]{13126, 13134, 13137})
        {
            // Hazard in current chunk
            Tile[][][] hazardInChunk = new Tile[4][104][104];
            hazardInChunk[0][50][50] = proxyTile(29241);
            hazardInChunk[0][54][54] = proxyTile(hazardId);
            assertFalse(SnapshotBuilder.computeSafePoh(
                proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, hazardInChunk, Collections.emptyList(), 0),
                false, false));

            // Hazard in adjacent chunk within 8 tiles (52 + 8 = 60)
            Tile[][][] hazardNearby = new Tile[4][104][104];
            hazardNearby[0][50][50] = proxyTile(29241);
            hazardNearby[0][60][52] = proxyTile(hazardId);
            assertFalse(SnapshotBuilder.computeSafePoh(
                proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, hazardNearby, Collections.emptyList(), 0),
                false, false));
        }

        // Hazard > 8 tiles away outside current chunk (distance 9 at x=61) is permitted
        Tile[][][] hazardFar = new Tile[4][104][104];
        hazardFar[0][50][50] = proxyTile(29241);
        hazardFar[0][61][52] = proxyTile(13137);
        assertTrue(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, hazardFar, Collections.emptyList(), 0),
            false, false));

        // 8. PvP varbit (VarbitID.PVP_AREA_CLIENT == 8121) non-zero -> false
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, validTiles, Collections.emptyList(), 1),
            false, false));

        // 9. Visible combat NPC (combatLevel > 0) in scene -> false
        NPC guardDog = proxyNpc(123, "Hellhound", 122);
        assertFalse(SnapshotBuilder.computeSafePoh(
            proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, validTiles, Collections.singletonList(guardDog), 0),
            false, false));

        // 10. inCombat or hasAttackers -> false
        Client cleanClient = proxyPohClient(GameState.LOGGED_IN, true, validChunks, 0, 52, 52, validTiles, Collections.emptyList(), 0);
        assertFalse(SnapshotBuilder.computeSafePoh(cleanClient, true, false));
        assertFalse(SnapshotBuilder.computeSafePoh(cleanClient, false, true));
        assertTrue(SnapshotBuilder.computeSafePoh(cleanClient, false, false));
    }

    // =========================================================================
    // Bug 3A: PoH House Board (52)
    // =========================================================================

    @Test
    void pohHouseBoardUsesBidirectionalYBandExcludesRefreshDetectsScrollAndDecodesTiers()
    {
        // Scroll viewport container: y=100..220 (height=120), scrollY=36
        Widget scrollContainer = proxyWidget(
            (52 << 16) | 8, "", "", null, new Rectangle(30, 100, 440, 120),
            false, false, 36, 400, null, null, null);

        // 5 host rows:
        // Row 0 (y=110..126): Inside clip, matches shuffled btn[2] (Ornate pool=5, Ornate jbox=3) -> "ok"
        // Row 1 (y=134..150): Inside clip, matches btn[0] (Fancy pool=4, Fancy jbox=2) -> "ok"
        // Row 2 (y=158..174): Inside clip, two buttons in same Y-band (btn[1] & btn[3]) -> "ambiguous"
        // Row 3 (y=182..198): Inside clip, button overlaps Refresh Data footer -> "ambiguous"
        // Row 4 (y=230..246): Scrolled outside clipRect (y=100..220), matches btn[4] -> "scrolled", needs_scroll=true
        Widget n0 = proxyWidget(0, "OrnateHost", "", null, new Rectangle(40, 110, 90, 16), false, false, 0, 0, null, null, null);
        Widget n1 = proxyWidget(0, "FancyHost", "", null, new Rectangle(40, 134, 90, 16), false, false, 0, 0, null, null, null);
        Widget n2 = proxyWidget(0, "AmbigHost", "", null, new Rectangle(40, 158, 90, 16), false, false, 0, 0, null, null, null);
        Widget n3 = proxyWidget(0, "RefreshOverlapHost", "", null, new Rectangle(40, 182, 90, 16), false, false, 0, 0, null, null, null);
        Widget n4 = proxyWidget(0, "ScrolledHost", "", null, new Rectangle(40, 230, 90, 16), false, false, 0, 0, null, null, null);

        // Shuffled Enter buttons in 52:19 + Refresh Data button injected in footer (and overlapping n3's enter button)
        Widget bForN1 = proxyWidget(0, "Enter", "", new String[]{"Enter"}, new Rectangle(410, 132, 45, 20), false, false, 0, 0, null, null, null);
        Widget bAmbigA = proxyWidget(0, "Enter", "", new String[]{"Enter"}, new Rectangle(410, 156, 45, 16), false, false, 0, 0, null, null, null);
        Widget bForN0 = proxyWidget(0, "Enter", "", new String[]{"Enter"}, new Rectangle(410, 108, 45, 20), false, false, 0, 0, null, null, null);
        Widget bAmbigB = proxyWidget(0, "Enter", "", new String[]{"Enter"}, new Rectangle(410, 164, 45, 14), false, false, 0, 0, null, null, null);
        Widget bOverlapRefresh = proxyWidget(0, "Enter", "", new String[]{"Enter"}, new Rectangle(410, 180, 45, 20), false, false, 0, 0, null, null, null);
        Widget bFakeRefreshIn19 = proxyWidget(0, "Refresh Data", "", new String[]{"Enter", "Refresh Data"}, new Rectangle(410, 200, 45, 16), false, false, 0, 0, null, null, null);
        Widget bForN4Scrolled = proxyWidget(0, "Enter", "", new String[]{"Enter"}, new Rectangle(410, 228, 45, 20), false, false, 0, 0, null, null, null);

        Widget refreshFooter = proxyWidget(0, "Refresh Data", "", new String[]{"Refresh Data"}, new Rectangle(400, 185, 80, 22), false, false, 0, 0, null, null, null);
        Widget visitLastFooter = proxyWidget(0, "Visit-Last", "", new String[]{"Visit-Last"}, new Rectangle(300, 290, 90, 22), false, false, 0, 0, null, null, null);

        // Feature columns (shuffled Y order!)
        Widget altar0 = proxyWidget(0, "Y", "", null, new Rectangle(180, 110, 20, 16), false, false, 0, 0, null, null, null);
        Widget altar4 = proxyWidget(0, "Y", "", null, new Rectangle(180, 230, 20, 16), false, false, 0, 0, null, null, null);
        Widget pool0 = proxyWidget(0, "Ornate", "", null, new Rectangle(310, 110, 50, 16), false, false, 0, 0, null, null, null);
        Widget pool1 = proxyWidget(0, "Fancy", "", null, new Rectangle(310, 134, 50, 16), false, false, 0, 0, null, null, null);
        Widget pool4 = proxyWidget(0, "Rejuvenation", "", null, new Rectangle(310, 230, 50, 16), false, false, 0, 0, null, null, null);
        Widget jbox0 = proxyWidget(0, "Ornate", "", null, new Rectangle(260, 110, 45, 16), false, false, 0, 0, null, null, null);
        Widget jbox1 = proxyWidget(0, "Fancy", "", null, new Rectangle(260, 134, 45, 16), false, false, 0, 0, null, null, null);
        Widget jbox4 = proxyWidget(0, "Basic", "", null, new Rectangle(260, 230, 45, 16), false, false, 0, 0, null, null, null);

        Widget namesCol = proxyWidget((52 << 16) | 9, "", "", null, new Rectangle(40, 100, 90, 300), false, false, 0, 0, scrollContainer, new Widget[]{n0, n1, n2, n3, n4}, null);
        Widget buttonsCol = proxyWidget((52 << 16) | 19, "", "", null, new Rectangle(410, 100, 45, 300), false, false, 0, 0, scrollContainer,
            new Widget[]{bForN1, bAmbigA, bForN0, bAmbigB, bOverlapRefresh, bFakeRefreshIn19, bForN4Scrolled}, null);

        Map<String, Widget> widgets = new HashMap<>();
        widgets.put("52:0", proxyWidget(52 << 16, "", "", null, new Rectangle(10, 10, 490, 320), false, false, 0, 0, null, null, null));
        widgets.put("52:8", scrollContainer);
        widgets.put("52:9", namesCol);
        widgets.put("52:13", proxyWidget(0, "", "", null, new Rectangle(180, 100, 20, 300), false, false, 0, 0, scrollContainer, new Widget[]{altar4, altar0}, null));
        widgets.put("52:15", proxyWidget(0, "", "", null, new Rectangle(260, 100, 45, 300), false, false, 0, 0, scrollContainer, new Widget[]{jbox4, jbox1, jbox0}, null));
        widgets.put("52:16", proxyWidget(0, "", "", null, new Rectangle(310, 100, 50, 300), false, false, 0, 0, scrollContainer, new Widget[]{pool4, pool0, pool1}, null));
        widgets.put("52:19", buttonsCol);
        widgets.put("52:21", refreshFooter);
        widgets.put("52:22", visitLastFooter);

        Client client = proxyUiClient(330, widgets, Collections.emptyMap(), null);
        JsonObject res = SnapshotBuilder.buildPohOnly(client);
        JsonObject hb = res.getAsJsonObject("house_board");

        assertTrue(hb.get("open").getAsBoolean());
        assertEquals(36, hb.get("scroll_offset").getAsInt());
        String boardId1 = hb.get("board_instance_id").getAsString();
        assertEquals(12, boardId1.length());

        JsonArray hosts = hb.getAsJsonArray("hosts");
        assertEquals(5, hosts.size());

        // Row 0: OrnateHost -> matched shuffled bForN0 (y=108), tier 5 pool, tier 3 jbox
        JsonObject h0 = hosts.get(0).getAsJsonObject();
        assertEquals("OrnateHost", h0.get("host_name").getAsString());
        assertEquals("ok", h0.get("enter_box_reason").getAsString());
        assertFalse(h0.get("needs_scroll").getAsBoolean());
        assertEquals(108, h0.getAsJsonArray("enter_box").get(1).getAsInt());
        assertTrue(h0.get("gilded_altar").getAsBoolean());
        assertEquals("Ornate", h0.get("pool_text").getAsString());
        assertEquals(5, h0.get("pool_tier").getAsInt());
        assertTrue(h0.get("pool").getAsBoolean());
        assertEquals("Ornate", h0.get("jewellery_box_text").getAsString());
        assertEquals(3, h0.get("jewellery_box_tier").getAsInt());
        assertTrue(h0.get("jewellery_box").getAsBoolean());

        // Row 1: FancyHost -> matched shuffled bForN1 (y=132), tier 4 pool, tier 2 jbox
        JsonObject h1 = hosts.get(1).getAsJsonObject();
        assertEquals("ok", h1.get("enter_box_reason").getAsString());
        assertEquals(132, h1.getAsJsonArray("enter_box").get(1).getAsInt());
        assertEquals(4, h1.get("pool_tier").getAsInt());
        assertEquals(2, h1.get("jewellery_box_tier").getAsInt());

        // Row 2: AmbigHost -> two buttons in Y-band -> ambiguous, enter_box=null, needs_scroll=false
        JsonObject h2 = hosts.get(2).getAsJsonObject();
        assertEquals("ambiguous", h2.get("enter_box_reason").getAsString());
        assertFalse(h2.get("needs_scroll").getAsBoolean());
        assertTrue(h2.get("enter_box").isJsonNull());

        // Row 3: RefreshOverlapHost -> button overlaps Refresh Data -> ambiguous, enter_box=null, needs_scroll=false
        JsonObject h3 = hosts.get(3).getAsJsonObject();
        assertEquals("ambiguous", h3.get("enter_box_reason").getAsString());
        assertFalse(h3.get("needs_scroll").getAsBoolean());
        assertTrue(h3.get("enter_box").isJsonNull());

        // Row 4: ScrolledHost -> outside scrollContainer y=100..220 -> scrolled, needs_scroll=true, enter_box=null
        JsonObject h4 = hosts.get(4).getAsJsonObject();
        assertEquals("scrolled", h4.get("enter_box_reason").getAsString());
        assertTrue(h4.get("needs_scroll").getAsBoolean());
        assertTrue(h4.get("enter_box").isJsonNull());
        assertEquals(3, h4.get("pool_tier").getAsInt());
        assertEquals(1, h4.get("jewellery_box_tier").getAsInt());

        // Verify tier decoders directly for every tier
        assertEquals(5, SnapshotBuilder.decodePohPoolTier("Ornate Rejuvenation"));
        assertEquals(4, SnapshotBuilder.decodePohPoolTier("Fancy"));
        assertEquals(3, SnapshotBuilder.decodePohPoolTier("Rejuvenation"));
        assertEquals(2, SnapshotBuilder.decodePohPoolTier("Revitalisation"));
        assertEquals(1, SnapshotBuilder.decodePohPoolTier("Restoration"));
        assertEquals(0, SnapshotBuilder.decodePohPoolTier("-"));
        assertEquals(0, SnapshotBuilder.decodePohPoolTier("Unknown"));
        assertEquals(3, SnapshotBuilder.decodePohJewelleryBoxTier("Ornate"));
        assertEquals(2, SnapshotBuilder.decodePohJewelleryBoxTier("Fancy"));
        assertEquals(1, SnapshotBuilder.decodePohJewelleryBoxTier("Basic"));
        assertEquals(0, SnapshotBuilder.decodePohJewelleryBoxTier("-"));

        // Verify board_instance_id stays stable across scroll_offset change on the same roster
        Widget scrollContainerScrolled = proxyWidget(
            (52 << 16) | 8, "", "", null, new Rectangle(30, 100, 440, 120),
            false, false, 96, 400, null, null, null);
        widgets.put("52:8", scrollContainerScrolled);
        widgets.put("52:9", proxyWidget((52 << 16) | 9, "", "", null, new Rectangle(40, 100, 90, 300), false, false, 0, 0, scrollContainerScrolled, new Widget[]{n0, n1, n2, n3, n4}, null));
        JsonObject hbScrolled = SnapshotBuilder.buildPohOnly(client).getAsJsonObject("house_board");
        assertEquals(96, hbScrolled.get("scroll_offset").getAsInt());
        assertEquals(boardId1, hbScrolled.get("board_instance_id").getAsString());
    }

    // =========================================================================
    // Bug 3B: World Switcher (69) Authoritative World List
    // =========================================================================

    @Test
    void worldSwitcherUsesAuthoritativeWorldListIgnoresWidgetSpritesAndFailsClosedWhenMissing()
    {
        // Stride-6 rows: W330 (P2P safe), W325 (PvP - widget lies and claims safe/F2P!), W400 (offline -1), W500 (missing from worldList)
        Widget wsScroll = proxyWidget(0, "", "", null, new Rectangle(550, 200, 180, 200), false, false, 0, 0, null, null, null);
        List<Widget> children = Arrays.asList(
            // W330: widget lies with wrong players & wrong activity
            proxyWidget(0, "", "", new String[]{"Switch"}, new Rectangle(555, 210, 170, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "Free", null, new Rectangle(556, 210, 12, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "330", "", null, new Rectangle(570, 210, 28, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "", null, new Rectangle(600, 210, 16, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "9999", "", null, new Rectangle(620, 210, 36, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "Fake Widget Activity", "", null, new Rectangle(660, 210, 65, 16), false, false, 0, 0, null, null, null),
            // W325: PvP world in World[]
            proxyWidget(0, "", "", new String[]{"Switch"}, new Rectangle(555, 230, 170, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "Members", null, new Rectangle(556, 230, 12, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "325", "", null, new Rectangle(570, 230, 28, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "", null, new Rectangle(600, 230, 16, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "420", "", null, new Rectangle(620, 230, 36, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "Safe Trade", "", null, new Rectangle(660, 230, 65, 16), false, false, 0, 0, null, null, null),
            // W400: offline world (playerCount == -1)
            proxyWidget(0, "", "", new String[]{"Switch"}, new Rectangle(555, 250, 170, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "", null, new Rectangle(556, 250, 12, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "400", "", null, new Rectangle(570, 250, 28, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "", null, new Rectangle(600, 250, 16, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "0", "", null, new Rectangle(620, 250, 36, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "", null, new Rectangle(660, 250, 65, 16), false, false, 0, 0, null, null, null),
            // W500: missing from getWorldList()
            proxyWidget(0, "", "", new String[]{"Switch"}, new Rectangle(555, 270, 170, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "Members", null, new Rectangle(556, 270, 12, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "500", "", null, new Rectangle(570, 270, 28, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "", "", null, new Rectangle(600, 270, 16, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "500", "", null, new Rectangle(620, 270, 36, 16), false, false, 0, 0, null, null, null),
            proxyWidget(0, "Missing World", "", null, new Rectangle(660, 270, 65, 16), false, false, 0, 0, null, null, null)
        );
        Map<String, Widget> widgets = new HashMap<>();
        widgets.put("69:17", wsScroll);
        widgets.put("69:18", proxyWidget(0, "", "", null, new Rectangle(550, 200, 180, 200), false, false, 0, 0, null, children.toArray(new Widget[0]), null));

        World[] worldList = new World[]{
            proxyWorld(330, EnumSet.of(WorldType.MEMBERS), 1842, "<col=ffffff>House Party - Rimmington</col>"),
            proxyWorld(325, EnumSet.of(WorldType.PVP, WorldType.MEMBERS), 312, "PvP World"),
            proxyWorld(400, EnumSet.noneOf(WorldType.class), -1, "Offline")
        };

        Client client = proxyUiClient(301, widgets, Collections.emptyMap(), worldList);
        JsonArray worlds = SnapshotBuilder.buildUiModalsOnly(client, null)
            .getAsJsonObject("world_switcher").getAsJsonArray("worlds");
        assertEquals(4, worlds.size());

        // W330: authoritative from world_list
        JsonObject w330 = worlds.get(0).getAsJsonObject();
        assertEquals(330, w330.get("world").getAsInt());
        assertTrue(w330.get("members").getAsBoolean());
        assertEquals(1842, w330.get("players").getAsInt());
        assertEquals("House Party - Rimmington", w330.get("activity").getAsString());
        assertEquals("world_list", w330.get("metadata_source").getAsString());
        assertEquals(1, w330.getAsJsonArray("world_types").size());
        assertEquals("MEMBERS", w330.getAsJsonArray("world_types").get(0).getAsString());

        // W325: PvP world types sorted ["MEMBERS", "PVP"]
        JsonObject w325 = worlds.get(1).getAsJsonObject();
        assertEquals(325, w325.get("world").getAsInt());
        assertTrue(w325.get("members").getAsBoolean());
        assertEquals(312, w325.get("players").getAsInt());
        assertEquals("PvP World", w325.get("activity").getAsString());
        assertEquals("world_list", w325.get("metadata_source").getAsString());
        JsonArray w325Types = w325.getAsJsonArray("world_types");
        assertEquals(2, w325Types.size());
        assertEquals("MEMBERS", w325Types.get(0).getAsString());
        assertEquals("PVP", w325Types.get(1).getAsString());

        // W400: offline (-1) -> players is JsonNull, members=false, world_types=[]
        JsonObject w400 = worlds.get(2).getAsJsonObject();
        assertEquals(400, w400.get("world").getAsInt());
        assertFalse(w400.get("members").getAsBoolean());
        assertTrue(w400.get("players").isJsonNull());
        assertEquals("world_list", w400.get("metadata_source").getAsString());
        assertEquals(0, w400.getAsJsonArray("world_types").size());

        // W500: missing from getWorldList() -> metadata_source="unknown", nulls (never fabricated)
        JsonObject w500 = worlds.get(3).getAsJsonObject();
        assertEquals(500, w500.get("world").getAsInt());
        assertTrue(w500.get("members").isJsonNull());
        assertTrue(w500.get("players").isJsonNull());
        assertTrue(w500.get("activity").isJsonNull());
        assertEquals(0, w500.getAsJsonArray("world_types").size());
        assertEquals("unknown", w500.get("metadata_source").getAsString());

        // Null worldList -> all entries emit unknown + nulls
        Client nullListClient = proxyUiClient(301, widgets, Collections.emptyMap(), null);
        JsonArray unknownWorlds = SnapshotBuilder.buildUiModalsOnly(nullListClient, 330)
            .getAsJsonObject("world_switcher").getAsJsonArray("worlds");
        assertEquals(1, unknownWorlds.size());
        JsonObject unk330 = unknownWorlds.get(0).getAsJsonObject();
        assertEquals("unknown", unk330.get("metadata_source").getAsString());
        assertTrue(unk330.get("members").isJsonNull());
        assertTrue(unk330.get("players").isJsonNull());
        assertTrue(unk330.get("activity").isJsonNull());
    }

    // =========================================================================
    // Bug 3C: Group 193 (DIALOG_SPRITE) Confirmation Modal Handling
    // =========================================================================

    @Test
    void group193DialogueHandlesExplicitButtonsPleaseWaitContinueAndFailClosedFallback()
    {
        // 1. Explicit clickable buttons ("Switch world", "Cancel") + duplicate button deduplication
        Widget prompt = proxyWidget(ComponentID.DIALOG_SPRITE_TEXT, "Switch to World 330?", "", null,
            new Rectangle(50, 360, 400, 40), false, false, 0, 0, null, null, null);
        Widget btnSwitch = proxyWidget(0, "Switch world", "", new String[]{"Switch world"},
            new Rectangle(100, 420, 120, 24), false, true, 0, 0, null, null, null);
        Widget btnSwitchDup = proxyWidget(0, "Switch world", "", new String[]{"Switch world"},
            new Rectangle(100, 420, 120, 24), false, true, 0, 0, null, null, null);
        Widget btnCancel = proxyWidget(0, "Cancel", "", new String[]{"Cancel"},
            new Rectangle(260, 420, 100, 24), false, true, 0, 0, null, null, null);
        Widget rootWithBtns = proxyWidget(193 << 16, "", "", null,
            new Rectangle(0, 338, 519, 142), false, false, 0, 0, null,
            new Widget[]{btnSwitch, btnSwitchDup, btnCancel}, null);

        Map<Integer, Widget> comps1 = Collections.singletonMap(ComponentID.DIALOG_SPRITE_TEXT, prompt);
        Map<String, Widget> grp1 = Collections.singletonMap("193:0", rootWithBtns);
        JsonObject dlgBtns = SnapshotBuilder.buildDialogue(proxyUiClient(301, grp1, comps1, null));

        assertTrue(dlgBtns.get("open").getAsBoolean());
        assertEquals("options", dlgBtns.get("kind").getAsString());
        assertEquals(193, dlgBtns.get("widget_group").getAsInt());
        assertTrue(dlgBtns.get("continue_box").isJsonNull());
        assertFalse(dlgBtns.get("has_hotkeys").getAsBoolean());
        assertEquals("Switch to World 330?", dlgBtns.get("text").getAsString());
        assertEquals(12, dlgBtns.get("dialogue_hash").getAsString().length());
        JsonArray items = dlgBtns.getAsJsonArray("option_items");
        assertEquals(2, items.size(), "Duplicate (label, box) button must be deduplicated");
        assertTrue(items.get(0).getAsJsonObject().get("key").isJsonNull());
        assertEquals(1, items.get(0).getAsJsonObject().get("index").getAsInt());
        assertEquals("Switch world", items.get(0).getAsJsonObject().get("text").getAsString());
        assertEquals(100, items.get(0).getAsJsonObject().getAsJsonArray("box").get(0).getAsInt());
        assertTrue(items.get(1).getAsJsonObject().get("key").isJsonNull());
        assertEquals(2, items.get(1).getAsJsonObject().get("index").getAsInt());
        assertEquals("Cancel", items.get(1).getAsJsonObject().get("text").getAsString());

        // 2. Visible non-prompt "Please wait..." child -> kind="please_wait", continue_box=null
        Widget waitChild = proxyWidget(0, "Please wait...", "", null,
            new Rectangle(140, 440, 220, 20), false, false, 0, 0, null, null, null);
        Widget rootWait = proxyWidget(193 << 16, "", "", null,
            new Rectangle(0, 338, 519, 142), false, false, 0, 0, null, new Widget[]{waitChild}, null);
        JsonObject dlgWait = SnapshotBuilder.buildDialogue(
            proxyUiClient(301, Collections.singletonMap("193:0", rootWait), comps1, null));
        assertTrue(dlgWait.get("open").getAsBoolean());
        assertEquals("please_wait", dlgWait.get("kind").getAsString());
        assertEquals(193, dlgWait.get("widget_group").getAsInt());
        assertTrue(dlgWait.get("is_please_wait").getAsBoolean());
        assertTrue(dlgWait.get("continue_box").isJsonNull());
        assertEquals(12, dlgWait.get("dialogue_hash").getAsString().length());

        // 3. Visible non-prompt "Click here to continue" child with valid bounds -> kind="continue"
        Widget contChild = proxyWidget(0, "Click here to continue", "", new String[]{"Continue"},
            new Rectangle(140, 440, 220, 20), false, false, 0, 0, null, null, null);
        Widget rootCont = proxyWidget(193 << 16, "", "", null,
            new Rectangle(0, 338, 519, 142), false, false, 0, 0, null, new Widget[]{contChild}, null);
        JsonObject dlgCont = SnapshotBuilder.buildDialogue(
            proxyUiClient(301, Collections.singletonMap("193:0", rootCont), comps1, null));
        assertTrue(dlgCont.get("open").getAsBoolean());
        assertEquals("continue", dlgCont.get("kind").getAsString());
        assertEquals(193, dlgCont.get("widget_group").getAsInt());
        assertEquals(440, dlgCont.getAsJsonArray("continue_box").get(1).getAsInt());
        assertEquals(12, dlgCont.get("dialogue_hash").getAsString().length());

        // 4. Hidden/unpopulated confirmation (only prompt visible; no buttons, no continue control) -> options, has_hotkeys=false, option_items=[]
        Widget hiddenBtn = proxyWidget(0, "Switch world", "", new String[]{"Switch world"},
            new Rectangle(100, 420, 120, 24), true, true, 0, 0, null, null, null);
        Widget rootEmpty = proxyWidget(193 << 16, "", "", null,
            new Rectangle(0, 338, 519, 142), false, false, 0, 0, null, new Widget[]{hiddenBtn}, null);
        JsonObject dlgUnpop = SnapshotBuilder.buildDialogue(
            proxyUiClient(301, Collections.singletonMap("193:0", rootEmpty), comps1, null));
        assertTrue(dlgUnpop.get("open").getAsBoolean());
        assertEquals("options", dlgUnpop.get("kind").getAsString());
        assertEquals(193, dlgUnpop.get("widget_group").getAsInt());
        assertTrue(dlgUnpop.get("continue_box").isJsonNull());
        assertFalse(dlgUnpop.get("has_hotkeys").getAsBoolean());
        assertEquals(0, dlgUnpop.getAsJsonArray("option_items").size());
        assertEquals(12, dlgUnpop.get("dialogue_hash").getAsString().length());

        // 5. DIALOG_SPRITE_TEXT containing "Click here to continue" text must NOT trigger kind="continue"
        Widget sneakyPrompt = proxyWidget(ComponentID.DIALOG_SPRITE_TEXT, "Click here to continue? No, confirm first.", "", null,
            new Rectangle(50, 360, 400, 40), false, false, 0, 0, null, null, null);
        JsonObject dlgSneaky = SnapshotBuilder.buildDialogue(
            proxyUiClient(301, Collections.emptyMap(), Collections.singletonMap(ComponentID.DIALOG_SPRITE_TEXT, sneakyPrompt), null));
        assertEquals("options", dlgSneaky.get("kind").getAsString());
        assertFalse(dlgSneaky.get("has_hotkeys").getAsBoolean());
        assertEquals(0, dlgSneaky.getAsJsonArray("option_items").size());
    }
}
