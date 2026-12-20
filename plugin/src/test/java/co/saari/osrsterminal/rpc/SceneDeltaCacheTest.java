package co.saari.osrsterminal.rpc;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.awt.Rectangle;
import java.lang.reflect.Proxy;
import java.util.Collections;
import java.util.List;
import net.runelite.api.Client;
import net.runelite.api.DecorativeObject;
import net.runelite.api.GameObject;
import net.runelite.api.GameState;
import net.runelite.api.GroundObject;
import net.runelite.api.ItemComposition;
import net.runelite.api.NPC;
import net.runelite.api.NPCComposition;
import net.runelite.api.ObjectComposition;
import net.runelite.api.Player;
import net.runelite.api.Tile;
import net.runelite.api.TileItem;
import net.runelite.api.WallObject;
import net.runelite.api.WorldView;
import net.runelite.api.coords.WorldPoint;
import net.runelite.api.events.GameStateChanged;
import net.runelite.api.events.VarbitChanged;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class SceneDeltaCacheTest
{
    @Test
    void incrementalSpawnDespawnDrivesEntitiesWithCacheHitAndZeroFullSceneScan()
    {
        SceneDeltaCache cache = new SceneDeltaCache();
        assertFalse(cache.hasEntries());

        WorldPoint playerWp = new WorldPoint(3222, 3218, 0);
        WorldPoint oakWp = new WorldPoint(3224, 3218, 0);
        WorldPoint doorWp = new WorldPoint(3223, 3219, 0);
        WorldPoint rugWp = new WorldPoint(3222, 3219, 0);
        WorldPoint bannerWp = new WorldPoint(3221, 3218, 0);
        WorldPoint bonesWp = new WorldPoint(3223, 3218, 0);

        GameObject oakTree = proxyTileObject(GameObject.class, 100L, 10820, oakWp, new Rectangle(120, 120, 40, 40));
        WallObject door = proxyTileObject(WallObject.class, 200L, 1535, doorWp, new Rectangle(160, 140, 20, 40));
        GroundObject trap = proxyTileObject(GroundObject.class, 300L, 9380, rugWp, new Rectangle(140, 160, 20, 20));
        DecorativeObject banner = proxyTileObject(DecorativeObject.class, 400L, 9999, bannerWp, new Rectangle(80, 80, 10, 10));
        Tile bonesTile = proxyTile(bonesWp);
        TileItem bones = proxyTileItem(526, 1);
        NPC goblin = proxyNpc(3028, 7, "Goblin", 2, new WorldPoint(3225, 3218, 0),
            new String[]{"Attack", "Examine"}, new Rectangle(200, 150, 30, 30));

        cache.addObject("game", null, oakTree);
        cache.addObject("wall", null, door);
        cache.addObject("ground", null, trap);
        cache.addObject("decor", null, banner);
        cache.addGroundItem(bonesTile, bones);
        cache.updateGroundItemQuantity(bonesTile, bones, 3);
        cache.addNpc(goblin);

        assertTrue(cache.hasEntries());
        assertEquals(4, cache.getObjectCount());
        assertEquals(1, cache.getGroundItemTileCount());
        assertEquals(1, cache.getNpcCount());

        // WorldView throws if getScene() is touched — proving cache path completely skips 104x104 scene scan!
        WorldView viewNoScene = (WorldView) Proxy.newProxyInstance(
            WorldView.class.getClassLoader(),
            new Class<?>[]{WorldView.class},
            (p, m, a) -> {
                if ("getScene".equals(m.getName()))
                {
                    throw new AssertionError("Full 104x104 scene scan must not run when SceneDeltaCache is warm");
                }
                if ("getPlane".equals(m.getName())) return 0;
                return defaultValue(m.getReturnType());
            }
        );

        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return playerWp;
                if ("getWorldView".equals(m.getName())) return viewNoScene;
                return defaultValue(m.getReturnType());
            }
        );

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 500;
                    case "getLocalPlayer": return local;
                    case "getTopLevelWorldView": return viewNoScene;
                    case "getViewportXOffset": return 0;
                    case "getViewportYOffset": return 0;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    case "getObjectDefinition":
                        int oid = (Integer) a[0];
                        if (oid == 10820) return proxyObjectComp("Oak tree", new String[]{"Chop down"});
                        if (oid == 1535) return proxyObjectComp("Door", new String[]{"Open"});
                        if (oid == 9380) return proxyObjectComp("Box trap", new String[]{"Check"});
                        if (oid == 9999) return proxyObjectComp("Wall banner", new String[]{null});
                        return null;
                    case "getItemDefinition":
                        return (ItemComposition) Proxy.newProxyInstance(
                            ItemComposition.class.getClassLoader(),
                            new Class<?>[]{ItemComposition.class},
                            (ip, im, ia) -> "getName".equals(im.getName()) ? "Bones" : defaultValue(im.getReturnType())
                        );
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject res = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(16, true, null, null, 64), Collections.emptyMap(), cache);
        assertTrue(res.get("cache_hit").getAsBoolean());
        assertTrue(res.get("build_us").getAsLong() >= 0L);
        assertEquals(1, res.getAsJsonArray("npcs").size());
        assertEquals("Goblin", res.getAsJsonArray("npcs").get(0).getAsJsonObject().get("name").getAsString());
        // Actionable objects: door (dist 1), trap (dist 1), oak (dist 2); banner skipped (no actions)
        JsonArray objs = res.getAsJsonArray("objects");
        assertEquals(3, objs.size());
        assertEquals(1, res.getAsJsonArray("ground_items").size());
        assertEquals(3, res.getAsJsonArray("ground_items").get(0).getAsJsonObject().get("qty").getAsInt());

        // Despawn oak tree, bones, and goblin -> immediately reflected without scene scan
        cache.removeObject("game", null, oakTree);
        cache.removeGroundItem(bonesTile, bones);
        cache.removeNpc(goblin);
        JsonObject afterDespawn = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(16, true, null, null, 64), Collections.emptyMap(), cache);
        assertTrue(afterDespawn.get("cache_hit").getAsBoolean());
        assertEquals(2, afterDespawn.getAsJsonArray("objects").size());
        assertEquals(0, afterDespawn.getAsJsonArray("ground_items").size());

        // Clear resets cache cleanly
        cache.clear();
        assertFalse(cache.hasEntries());
        assertEquals(0, cache.getObjectCount());
        assertEquals(0, cache.getNpcCount());
    }

    @Test
    void varbitChangedSkipsLoginBurstRecordsDeltasAndClearsOnLoginScreen()
    {
        RuneLiteRpcPlugin plugin = new RuneLiteRpcPlugin();

        // Login burst (ticksSinceLogin < 2): seeds baseline only, emits 0 diffs
        plugin.setTicksSinceLoginForTest(0);
        plugin.onVarbitChanged(makeVarbitEvent(62, 107, 0));
        plugin.onVarbitChanged(makeVarbitEvent(62, 107, 1));
        assertEquals(0, plugin.snapshotVarbitDiffs(0, 50).size());

        // After 2 ticks logged in: real transitions are recorded, no-ops ignored
        plugin.setTicksSinceLoginForTest(2);
        plugin.onVarbitChanged(makeVarbitEvent(62, 107, 1)); // unchanged -> ignored
        assertEquals(0, plugin.snapshotVarbitDiffs(0, 50).size());

        plugin.onVarbitChanged(makeVarbitEvent(62, 107, 2)); // 1 -> 2 recorded!
        plugin.onVarbitChanged(makeVarbitEvent(-1, 173, 0)); // new varp baseline -> ignored
        plugin.onVarbitChanged(makeVarbitEvent(-1, 173, 1)); // 0 -> 1 recorded!

        List<JsonObject> diffs = plugin.snapshotVarbitDiffs(0, 50);
        assertEquals(2, diffs.size());
        assertEquals(62, diffs.get(0).get("varbit_id").getAsInt());
        assertEquals(1, diffs.get(0).get("old_val").getAsInt());
        assertEquals(2, diffs.get(0).get("new_val").getAsInt());
        assertEquals(-1, diffs.get(1).get("varbit_id").getAsInt());
        assertEquals(173, diffs.get(1).get("varp_id").getAsInt());
        assertEquals(0, diffs.get(1).get("old_val").getAsInt());
        assertEquals(1, diffs.get(1).get("new_val").getAsInt());

        // Limit cap & snapshotRuntimeState include recent_varbit_diffs
        assertEquals(1, plugin.snapshotVarbitDiffs(0, 1).size());
        assertEquals(2, plugin.snapshotRuntimeState().getRecentVarbitDiffs().size());
        JsonObject snap = SnapshotBuilder.buildSnapshot(null, plugin.snapshotRuntimeState());
        assertEquals(2, snap.getAsJsonArray("recent_varbit_diffs").size());

        // GameStateChanged(LOADING) clears sceneCache
        plugin.getSceneCache().addNpc(proxyNpc(1, 1, "Test", 1, new WorldPoint(3200, 3200, 0), null, null));
        assertTrue(plugin.getSceneCache().hasEntries());
        GameStateChanged loading = new GameStateChanged();
        loading.setGameState(GameState.LOADING);
        plugin.onGameStateChanged(loading);
        assertFalse(plugin.getSceneCache().hasEntries());
    }

    @Test
    void liveViewNpcsAreAlwaysReturnedEvenWhenSceneCacheWasClearedOnLoadingAndPartiallyRepopulated()
    {
        WorldPoint playerWp = new WorldPoint(2520, 3496, 0);
        NPC almera = proxyNpc(4181, 10, "Almera", 0, new WorldPoint(2521, 3495, 0),
            new String[]{"Talk-to"}, new Rectangle(240, 160, 28, 42));
        NPC hudon = proxyNpc(4182, 11, "Hudon", 0, new WorldPoint(2512, 3481, 0),
            new String[]{"Talk-to"}, new Rectangle(120, 200, 26, 40));
        NPC fishingSpot = proxyNpc(1517, 12, "Fishing spot", 0, new WorldPoint(2516, 3490, 0),
            new String[]{"Lure", "Bait"}, new Rectangle(180, 190, 24, 24));
        GameObject door = proxyTileObject(GameObject.class, 501L, 1535, new WorldPoint(2521, 3496, 0),
            new Rectangle(220, 150, 20, 40));

        // Simulate GameState.LOADING clearing SceneDeltaCache, followed by objects + ONLY Hudon & Fishing spot
        // firing NpcSpawned (Almera was already loaded in view.npcs() and never re-fired NpcSpawned).
        SceneDeltaCache cache = new SceneDeltaCache();
        cache.addObject("game", null, door);
        cache.addNpc(hudon);
        cache.addNpc(fishingSpot);

        List<NPC> liveNpcList = java.util.Arrays.asList(almera, hudon, fishingSpot);
        @SuppressWarnings("unchecked")
        net.runelite.api.IndexedObjectSet<NPC> liveNpcSet =
            (net.runelite.api.IndexedObjectSet<NPC>) Proxy.newProxyInstance(
                net.runelite.api.IndexedObjectSet.class.getClassLoader(),
                new Class<?>[]{net.runelite.api.IndexedObjectSet.class},
                (p, m, a) -> "iterator".equals(m.getName()) ? liveNpcList.iterator() : defaultValue(m.getReturnType())
            );

        // WorldView throws if getScene() is touched — proving live view.npcs() NEVER triggers a 104x104 scan!
        WorldView viewWithLiveNpcs = (WorldView) Proxy.newProxyInstance(
            WorldView.class.getClassLoader(),
            new Class<?>[]{WorldView.class},
            (p, m, a) -> {
                if ("getScene".equals(m.getName()))
                {
                    throw new AssertionError("Full 104x104 scene scan must not run when object cache is warm");
                }
                if ("getPlane".equals(m.getName())) return 0;
                if ("npcs".equals(m.getName())) return liveNpcSet;
                return defaultValue(m.getReturnType());
            }
        );

        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return playerWp;
                if ("getWorldView".equals(m.getName())) return viewWithLiveNpcs;
                return defaultValue(m.getReturnType());
            }
        );

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 900;
                    case "getLocalPlayer": return local;
                    case "getTopLevelWorldView": return viewWithLiveNpcs;
                    case "getViewportXOffset": return 0;
                    case "getViewportYOffset": return 0;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    case "getObjectDefinition": return proxyObjectComp("Door", new String[]{"Open"});
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        // --name Almera MUST find Almera immediately with cache_hit=true!
        JsonObject almeraRes = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(20, true, "Almera", null, 64), Collections.emptyMap(), cache);
        assertTrue(almeraRes.get("cache_hit").getAsBoolean());
        JsonArray almeraNpcs = almeraRes.getAsJsonArray("npcs");
        assertEquals(1, almeraNpcs.size(), "Almera must be returned from live view.npcs() despite partial SceneDeltaCache");
        assertEquals("Almera", almeraNpcs.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(1, almeraNpcs.get(0).getAsJsonObject().get("distance").getAsInt());

        // Unfiltered radius=20 returns ALL 3 NPCs sorted by distance (Almera dist 1, Fishing spot dist 6, Hudon dist 15)
        JsonObject allRes = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(20, false, null, null, 64), Collections.emptyMap(), cache);
        JsonArray allNpcs = allRes.getAsJsonArray("npcs");
        assertEquals(3, allNpcs.size());
        assertEquals("Almera", allNpcs.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals("Fishing spot", allNpcs.get(1).getAsJsonObject().get("name").getAsString());
        assertEquals("Hudon", allNpcs.get(2).getAsJsonObject().get("name").getAsString());

        // Also verify: if cache has ONLY NPCs (0 objects), object cache_hit must be false (never silently drop objects)
        SceneDeltaCache npcOnlyCache = new SceneDeltaCache();
        npcOnlyCache.addNpc(hudon);
        WorldView viewEmptyScene = (WorldView) Proxy.newProxyInstance(
            WorldView.class.getClassLoader(),
            new Class<?>[]{WorldView.class},
            (p, m, a) -> {
                if ("getPlane".equals(m.getName())) return 0;
                if ("npcs".equals(m.getName())) return liveNpcSet;
                return defaultValue(m.getReturnType());
            }
        );
        Player localEmpty = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return playerWp;
                if ("getWorldView".equals(m.getName())) return viewEmptyScene;
                return defaultValue(m.getReturnType());
            }
        );
        Client clientNpcOnly = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 901;
                    case "getLocalPlayer": return localEmpty;
                    case "getTopLevelWorldView": return viewEmptyScene;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
        JsonObject npcOnlyRes = SnapshotBuilder.buildEntities(
            clientNpcOnly, new RpcHttpServer.EntityQuery(20, true, "Almera", null, 64), Collections.emptyMap(), npcOnlyCache);
        assertFalse(npcOnlyRes.get("cache_hit").getAsBoolean());
        assertEquals(1, npcOnlyRes.getAsJsonArray("npcs").size());
    }

    @Test
    void groundItemUpdateAndNpcRemovalRespectObjectIdentityAcrossCollisions()
    {
        SceneDeltaCache cache = new SceneDeltaCache();
        WorldPoint tileWp = new WorldPoint(3222, 3218, 0);
        Tile tile = proxyTile(tileWp);

        // Two distinct TileItem instances with the SAME item ID (526 = Bones) on the same tile
        TileItem stackA = proxyTileItem(526, 2);
        TileItem stackB = proxyTileItem(526, 7);
        cache.addGroundItem(tile, stackA);
        cache.addGroundItem(tile, stackB);

        // Updating stackB MUST update stackB only, leaving stackA at qty 2!
        cache.updateGroundItemQuantity(tile, stackB, 9);
        List<SceneDeltaCache.GroundItemEntry> entries = cache.getGroundItems().get(tileWp);
        assertEquals(2, entries.size());
        assertSame(stackA, entries.get(0).getItem());
        assertEquals(2, entries.get(0).getQuantity());
        assertSame(stackB, entries.get(1).getItem());
        assertEquals(9, entries.get(1).getQuantity());

        // Setting stackB qty=0 removes stackB only, leaving stackA intact!
        cache.updateGroundItemQuantity(tile, stackB, 0);
        entries = cache.getGroundItems().get(tileWp);
        assertEquals(1, entries.size());
        assertSame(stackA, entries.get(0).getItem());
        assertEquals(2, entries.get(0).getQuantity());

        // Stale NPC removal at reused index MUST NOT delete replacement NPC B!
        NPC npcA = proxyNpc(3028, 42, "Goblin A", 2, tileWp, new String[]{"Attack"}, null);
        NPC npcB = proxyNpc(3029, 42, "Goblin B", 5, tileWp, new String[]{"Attack"}, null);
        cache.addNpc(npcA);
        cache.addNpc(npcB);
        cache.removeNpc(npcA); // stale despawn for A
        assertEquals(1, cache.getNpcCount());
        assertSame(npcB, cache.getNpcs().iterator().next());

        // Removing B by its true identity DOES remove B
        cache.removeNpc(npcB);
        assertEquals(0, cache.getNpcCount());
    }

    private static VarbitChanged makeVarbitEvent(int varbitId, int varpId, int value)
    {
        VarbitChanged ev = new VarbitChanged();
        ev.setVarbitId(varbitId);
        ev.setVarpId(varpId);
        ev.setValue(value);
        return ev;
    }

    @SuppressWarnings("unchecked")
    private static <T> T proxyTileObject(Class<T> iface, long hash, int id, WorldPoint wp, Rectangle clickbox)
    {
        return (T) Proxy.newProxyInstance(
            iface.getClassLoader(),
            new Class<?>[]{iface},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getHash": return hash;
                    case "getId": return id;
                    case "getWorldLocation": return wp;
                    case "getClickbox": return clickbox;
                    case "getPlane": return wp.getPlane();
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Tile proxyTile(WorldPoint wp)
    {
        return (Tile) Proxy.newProxyInstance(
            Tile.class.getClassLoader(),
            new Class<?>[]{Tile.class},
            (p, m, a) -> "getWorldLocation".equals(m.getName()) ? wp : defaultValue(m.getReturnType())
        );
    }

    private static TileItem proxyTileItem(int id, int qty)
    {
        return (TileItem) Proxy.newProxyInstance(
            TileItem.class.getClassLoader(),
            new Class<?>[]{TileItem.class},
            (p, m, a) -> {
                if ("getId".equals(m.getName())) return id;
                if ("getQuantity".equals(m.getName())) return qty;
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static NPC proxyNpc(int id, int index, String name, int combatLevel, WorldPoint tile, String[] actions, Rectangle hull)
    {
        NPCComposition comp = (NPCComposition) Proxy.newProxyInstance(
            NPCComposition.class.getClassLoader(),
            new Class<?>[]{NPCComposition.class},
            (p, m, a) -> "getActions".equals(m.getName()) ? actions : defaultValue(m.getReturnType())
        );
        return (NPC) Proxy.newProxyInstance(
            NPC.class.getClassLoader(),
            new Class<?>[]{NPC.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return id;
                    case "getIndex": return index;
                    case "getName": return name;
                    case "getCombatLevel": return combatLevel;
                    case "getWorldLocation": return tile;
                    case "getTransformedComposition": return comp;
                    case "getComposition": return comp;
                    case "getConvexHull": return hull;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static ObjectComposition proxyObjectComp(String name, String[] actions)
    {
        return (ObjectComposition) Proxy.newProxyInstance(
            ObjectComposition.class.getClassLoader(),
            new Class<?>[]{ObjectComposition.class},
            (p, m, a) -> {
                if ("getName".equals(m.getName())) return name;
                if ("getActions".equals(m.getName())) return actions;
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static Object defaultValue(Class<?> returnType)
    {
        if (!returnType.isPrimitive()) return null;
        if (returnType == boolean.class) return false;
        if (returnType == int.class) return 0;
        if (returnType == long.class) return 0L;
        if (returnType == double.class) return 0.0;
        if (returnType == float.class) return 0.0f;
        if (returnType == short.class) return (short) 0;
        if (returnType == byte.class) return (byte) 0;
        if (returnType == char.class) return '\0';
        return null;
    }
}
