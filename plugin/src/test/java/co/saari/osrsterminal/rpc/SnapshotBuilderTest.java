package co.saari.osrsterminal.rpc;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.awt.Dimension;
import java.awt.Polygon;
import java.awt.Rectangle;
import java.awt.Shape;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import net.runelite.api.events.GameStateChanged;
import net.runelite.api.events.GameTick;
import net.runelite.api.Client;
import net.runelite.api.GameObject;
import net.runelite.api.GameState;
import net.runelite.api.GrandExchangeOffer;
import net.runelite.api.GrandExchangeOfferState;
import net.runelite.api.IndexedObjectSet;
import net.runelite.api.InventoryID;
import net.runelite.api.Item;
import net.runelite.api.ItemComposition;
import net.runelite.api.ItemContainer;
import net.runelite.api.Menu;
import net.runelite.api.MenuAction;
import net.runelite.api.MenuEntry;
import net.runelite.api.NPC;
import net.runelite.api.NPCComposition;
import net.runelite.api.ObjectComposition;
import net.runelite.api.Player;
import net.runelite.api.Point;
import net.runelite.api.Prayer;
import net.runelite.api.Scene;
import net.runelite.api.Skill;
import net.runelite.api.Tile;
import net.runelite.api.TileItem;
import net.runelite.api.VarClientInt;
import net.runelite.api.VarClientStr;
import net.runelite.api.World;
import net.runelite.api.WorldType;
import net.runelite.api.WorldView;
import net.runelite.api.coords.LocalPoint;
import net.runelite.api.coords.WorldPoint;
import net.runelite.api.events.StatChanged;
import net.runelite.api.gameval.InterfaceID;
import net.runelite.api.widgets.ComponentID;
import net.runelite.api.widgets.Widget;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class SnapshotBuilderTest
{
    @Test
    void loggedOutSnapshotMatchesSharedContractWithoutNullExceptions()
    {
        SnapshotBuilder.BankCache cachedBank = new SnapshotBuilder.BankCache(
            Collections.singletonList(new SnapshotBuilder.BankItem(995, 50000)),
            120
        );
        JsonObject snap = SnapshotBuilder.buildSnapshot(null, cachedBank);

        assertEquals(RpcHttpServer.SCHEMA_VERSION, snap.get("schema").getAsString());
        assertTrue(snap.get("ts_ms").getAsLong() > 0L);
        assertEquals(0, snap.get("tick").getAsInt());
        assertFalse(snap.get("logged_in").getAsBoolean());
        assertEquals(0, snap.get("world").getAsInt());

        JsonObject player = snap.getAsJsonObject("player");
        assertTrue(player.get("tile").isJsonNull());
        assertEquals(0, player.get("hp").getAsInt());
        assertEquals(-1, player.get("animation").getAsInt());
        assertTrue(player.get("interacting").isJsonNull());
        assertTrue(player.get("destination").isJsonNull());
        assertTrue(player.get("dest_remaining").isJsonNull());
        assertFalse(player.get("is_running").getAsBoolean());

        JsonObject bank = snap.getAsJsonObject("bank");
        assertFalse(bank.get("open").getAsBoolean());
        assertEquals(120, bank.get("last_seen_tick").getAsInt());
        assertEquals(1, bank.getAsJsonArray("items").size());
        assertEquals(995, bank.getAsJsonArray("items").get(0).getAsJsonObject().get("id").getAsInt());
        assertEquals(50000, bank.getAsJsonArray("items").get(0).getAsJsonObject().get("qty").getAsInt());

        assertTrue(snap.getAsJsonObject("menu").has("first_entry"));
        assertTrue(snap.get("last_selection").isJsonNull());
        assertEquals(0, snap.getAsJsonArray("recent_selections").size());
        assertFalse(snap.getAsJsonObject("input_prompt").get("open").getAsBoolean());
        assertEquals(0, snap.getAsJsonArray("recent_chat").size());
        assertEquals(0, snap.getAsJsonArray("dismissible_npcs").size());
        assertFalse(snap.getAsJsonObject("combat").get("in_combat").getAsBoolean());
        assertFalse(snap.get("safe_poh").getAsBoolean());
        assertTrue(snap.getAsJsonObject("window").has("input_ready"));
        assertTrue(snap.getAsJsonObject("window").has("screen_origin"));
        assertTrue(snap.getAsJsonObject("window").has("window_bounds"));
        assertTrue(snap.getAsJsonObject("window").has("stretched_size"));
    }

    @Test
    void loggedInSnapshotPopulatesV2FieldsAndOmitsPlayerName()
    {
        Item[] invItems = new Item[]{
            new Item(995, 12345),
            new Item(-1, 0),
            new Item(379, 5)
        };
        Item[] eqItems = new Item[]{
            new Item(1323, 1)
        };

        ItemContainer invContainer = proxyContainer(invItems);
        ItemContainer eqContainer = proxyContainer(eqItems);

        NPC targetNpc = proxyNpc(3010, 17, "<col=ffff00>Guard</col>", 21,
            new WorldPoint(3223, 3218, 0), new String[]{"Attack", "Examine"}, null, null);
        Player[] localRef = new Player[1];

        NPC attackerNpc = proxyNpc(3011, 18, "Jail Guard", 26,
            new WorldPoint(3221, 3218, 0), new String[]{"Attack"}, null, () -> localRef[0]);
        NPC friendlyQuestNpc = proxyNpc(2886, 21, "Aubury", 0,
            new WorldPoint(3222, 3217, 0), new String[]{"Talk-to", "Trade"}, null, () -> localRef[0]);
        NPC dismissFrog = proxyNpc(5429, 19, "Frog", 0,
            new WorldPoint(3222, 3219, 0), new String[]{"Talk-to", "Dismiss"}, new Rectangle(50, 50, 20, 20), () -> localRef[0]);
        Player otherPlayer = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(), new Class<?>[]{Player.class}, (p, m, a) -> defaultValue(m.getReturnType()));
        NPC otherPlayerFrog = proxyNpc(5430, 20, "Frog", 0,
            new WorldPoint(3224, 3219, 0), new String[]{"Dismiss"}, null, () -> otherPlayer);

        WorldView worldView = proxyWorldView(3200, 3200, 0,
            Arrays.asList(targetNpc, attackerNpc, friendlyQuestNpc, dismissFrog, otherPlayerFrog), null);

        Player localPlayer = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getWorldLocation": return new WorldPoint(3222, 3218, 0);
                    case "getWorldView": return worldView;
                    case "getAnimation": return 808;
                    case "getInteracting": return targetNpc;
                    case "getName": return "SECRET_ACCOUNT_DISPLAY_NAME";
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
        localRef[0] = localPlayer;

        // Bottom entry (index 0) is Walk, top entry (index 1) is Talk-to Hans
        MenuEntry walkEntry = proxyMenuEntry("Walk here", "", MenuAction.WALK, 0, 1, 2);
        MenuEntry talkEntry = proxyMenuEntry("Talk-to", "<col=ffff00>Hans</col>", MenuAction.NPC_FIRST_OPTION, 44, 10, 20);
        Menu menu = (Menu) Proxy.newProxyInstance(
            Menu.class.getClassLoader(),
            new Class<?>[]{Menu.class},
            (p, m, a) -> "getMenuEntries".equals(m.getName()) ? new MenuEntry[]{walkEntry, talkEntry} : defaultValue(m.getReturnType())
        );

        GrandExchangeOffer geOffer = (GrandExchangeOffer) Proxy.newProxyInstance(
            GrandExchangeOffer.class.getClassLoader(),
            new Class<?>[]{GrandExchangeOffer.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getState": return GrandExchangeOfferState.BUYING;
                    case "getItemId": return 561;
                    case "getTotalQuantity": return 100;
                    case "getQuantitySold": return 25;
                    case "getPrice": return 180L;
                    case "getSpent": return 4500L;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        Widget chatTitle = proxyWidget("Enter amount:", false);

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 777;
                    case "getWorld": return 302;
                    case "getLocalPlayer": return localPlayer;
                    case "getTopLevelWorldView": return worldView;
                    case "getWorldView": return worldView;
                    case "getMouseCanvasPosition": return new Point(55, 55);
                    case "getBoostedSkillLevel":
                        return a[0] == Skill.HITPOINTS ? 45 : (a[0] == Skill.PRAYER ? 31 : 50);
                    case "getRealSkillLevel":
                        return a[0] == Skill.HITPOINTS ? 50 : (a[0] == Skill.PRAYER ? 43 : 50);
                    case "getSkillExperience": return 101333;
                    case "getEnergy": return 8750;
                    case "getItemContainer":
                        if (a[0] == InventoryID.INVENTORY) return invContainer;
                        if (a[0] == InventoryID.EQUIPMENT) return eqContainer;
                        return null;
                    case "getGrandExchangeOffers": return new GrandExchangeOffer[]{geOffer};
                    case "getMenu": return menu;
                    case "isMenuOpen": return true;
                    case "getMenuX": return 100;
                    case "getMenuY": return 200;
                    case "getMenuWidth": return 150;
                    case "getMenuHeight": return 80;
                    case "getCanvasWidth": return 765;
                    case "getCanvasHeight": return 503;
                    case "getViewportXOffset": return 4;
                    case "getViewportYOffset": return 4;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    case "getCameraYaw": return 512;
                    case "getCameraPitch": return 256;
                    case "isStretchedEnabled": return true;
                    case "getStretchedDimensions": return new Dimension(1530, 1006);
                    case "getVarcIntValue":
                        return ((Integer) a[0]) == VarClientInt.INPUT_TYPE ? 7 : 0;
                    case "getVarcStrValue":
                        return ((Integer) a[0]) == VarClientStr.INPUT_TEXT ? "2500" : "";
                    case "getWidget":
                        if (a.length == 1 && ((Integer) a[0]) == ComponentID.CHATBOX_TITLE) return chatTitle;
                        return null;
                    case "getVarbitValue":
                        return ((Integer) a[0]) == 62 ? 3 : 0;
                    case "getVarpValue":
                        return ((Integer) a[0]) == 173 ? 1 : 0;
                    case "getBaseX": return 3200;
                    case "getBaseY": return 3200;
                    case "getPlane": return 0;
                    case "getLocalDestinationLocation":
                        // World tile (3227, 3221, 0) -> scene (27, 21)
                        return LocalPoint.fromScene(27, 21, worldView);
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject receipt = SnapshotBuilder.serializeSelectionReceipt(walkEntry, 776, 1700000000000L);
        JsonObject chatRow = new JsonObject();
        chatRow.addProperty("ts_ms", 1700000000100L);
        chatRow.addProperty("tick", 776);
        chatRow.addProperty("type", "GAMEMESSAGE");
        chatRow.addProperty("text", "I can't reach that.");
        JsonObject hitRow = new JsonObject();
        hitRow.addProperty("ts_ms", 1700000000200L);
        hitRow.addProperty("tick", 775);
        hitRow.addProperty("amount", 4);
        hitRow.addProperty("type", 16);

        SnapshotBuilder.RuntimeState rt = new SnapshotBuilder.RuntimeState(
            SnapshotBuilder.BankCache.EMPTY,
            receipt,
            Collections.singletonList(receipt),
            Collections.singletonList(chatRow),
            Collections.singletonList(hitRow)
        );

        JsonObject snap = SnapshotBuilder.buildSnapshot(client, rt);
        String rawJson = snap.toString();

        // Privacy invariant: never emit plaintext player name
        assertFalse(rawJson.contains("SECRET_ACCOUNT_DISPLAY_NAME"));

        // client_pointer
        assertEquals(55, snap.getAsJsonArray("client_pointer").get(0).getAsInt());
        assertEquals(55, snap.getAsJsonArray("client_pointer").get(1).getAsInt());

        // Menu row_box & first_entry
        JsonObject menuObj = snap.getAsJsonObject("menu");
        assertTrue(menuObj.get("open").getAsBoolean());
        JsonArray entries = menuObj.getAsJsonArray("entries");
        assertEquals(2, entries.size());
        // index 1 (top visual row 0): y = 200 + 19 + 0*15 = 219
        JsonArray topRowBox = entries.get(1).getAsJsonObject().getAsJsonArray("row_box");
        assertEquals(100, topRowBox.get(0).getAsInt());
        assertEquals(219, topRowBox.get(1).getAsInt());
        assertEquals(150, topRowBox.get(2).getAsInt());
        assertEquals(15, topRowBox.get(3).getAsInt());
        // index 0 (visual row 1): y = 200 + 19 + 15 = 234
        assertEquals(234, entries.get(0).getAsJsonObject().getAsJsonArray("row_box").get(1).getAsInt());

        JsonObject firstEntry = menuObj.getAsJsonObject("first_entry");
        assertEquals("Talk-to", firstEntry.get("option").getAsString());
        assertEquals("Hans", firstEntry.get("target").getAsString());
        assertFalse(firstEntry.get("is_walk_only").getAsBoolean());
        assertEquals("npc", firstEntry.get("kind").getAsString());

        // last_selection & recent_selections
        assertTrue(snap.getAsJsonObject("last_selection").get("is_walk_only").getAsBoolean());
        assertEquals(1, snap.getAsJsonArray("recent_selections").size());

        // input_prompt (Withdraw-X)
        JsonObject prompt = snap.getAsJsonObject("input_prompt");
        assertTrue(prompt.get("open").getAsBoolean());
        assertEquals(7, prompt.get("input_type").getAsInt());
        assertEquals("Enter amount:", prompt.get("title").getAsString());
        assertEquals("2500", prompt.get("value").getAsString());

        // recent_chat
        assertEquals(1, snap.getAsJsonArray("recent_chat").size());
        assertEquals("I can't reach that.", snap.getAsJsonArray("recent_chat").get(0).getAsJsonObject().get("text").getAsString());

        // dismissible_npcs (includes local frog, excludes other player's frog)
        JsonArray dismiss = snap.getAsJsonArray("dismissible_npcs");
        assertEquals(1, dismiss.size());
        assertEquals(5429, dismiss.get(0).getAsJsonObject().get("id").getAsInt());

        // combat (includes Jail Guard attacker + hitsplat, excludes non-combat dismissible Frog)
        JsonObject combat = snap.getAsJsonObject("combat");
        assertTrue(combat.get("in_combat").getAsBoolean());
        JsonArray attackers = combat.getAsJsonArray("attackers");
        assertEquals(1, attackers.size());
        assertEquals("Jail Guard", attackers.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(1, combat.getAsJsonArray("recent_hitsplats").size());

        // window stretched_size
        JsonObject win = snap.getAsJsonObject("window");
        assertTrue(win.get("stretched").getAsBoolean());
        assertEquals(1530, win.getAsJsonArray("stretched_size").get(0).getAsInt());
        assertEquals(1006, win.getAsJsonArray("stretched_size").get(1).getAsInt());

        // Scoped builders + v0.2.2 dest_remaining & is_running
        JsonObject snapPlayer = snap.getAsJsonObject("player");
        assertTrue(snapPlayer.get("is_running").getAsBoolean());
        assertEquals(5, snapPlayer.get("dest_remaining").getAsInt());

        JsonObject playerOnly = SnapshotBuilder.buildPlayerOnly(client);
        assertEquals(302, playerOnly.get("world").getAsInt());
        assertTrue(playerOnly.has("player"));
        assertFalse(playerOnly.has("inventory"));
        assertTrue(playerOnly.getAsJsonObject("player").get("is_running").getAsBoolean());
        assertEquals(5, playerOnly.getAsJsonObject("player").get("dest_remaining").getAsInt());

        // Projections test: in-scene tile (default plane) vs out-of-scene tile
        JsonObject proj = SnapshotBuilder.buildProjections(
            client,
            Arrays.asList(
                new RpcHttpServer.TileSpec(3225, 3220, null),
                new RpcHttpServer.TileSpec(3500, 3500, 0)
            )
        );
        assertTrue(proj.get("exact").getAsBoolean());
        assertEquals(3222, proj.getAsJsonArray("player_tile").get(0).getAsInt());
        assertEquals(512, proj.getAsJsonArray("camera_yaw_pitch").get(0).getAsInt());
        JsonArray projArr = proj.getAsJsonArray("projections");
        assertEquals(2, projArr.size());
        JsonObject p0 = projArr.get(0).getAsJsonObject();
        assertEquals(0, p0.getAsJsonArray("tile").get(2).getAsInt());
        assertTrue(p0.get("in_scene").getAsBoolean());
        assertEquals(3, p0.get("distance").getAsInt());
        JsonObject p1 = projArr.get(1).getAsJsonObject();
        assertFalse(p1.get("in_scene").getAsBoolean());
        assertFalse(p1.get("on_minimap").getAsBoolean());
        assertFalse(p1.get("in_viewport").getAsBoolean());
        assertTrue(p1.get("minimap_point").isJsonNull());
        assertTrue(p1.get("canvas_point").isJsonNull());

        JsonObject dialogueOnly = SnapshotBuilder.buildDialogueOnly(client);
        assertEquals("2500", dialogueOnly.getAsJsonObject("input_prompt").get("value").getAsString());

        JsonObject menuOnly = SnapshotBuilder.buildMenuOnly(client, receipt);
        assertEquals("Talk-to", menuOnly.getAsJsonObject("menu").getAsJsonObject("first_entry").get("option").getAsString());

        JsonObject varbits = SnapshotBuilder.buildVarbits(client, new int[]{62, 107});
        assertEquals(3, varbits.getAsJsonObject("varbits").get("62").getAsInt());
        assertEquals(0, varbits.getAsJsonObject("varbits").get("107").getAsInt());
    }

    @Test
    void entitiesFilteringDropsZeroActionScenerySupportsSubstringTileLimitAndPointerInHull()
    {
        WorldPoint playerWp = new WorldPoint(3104, 9571, 0);
        NPC sedridor = proxyNpc(11432, 5, "Archmage Sedridor", 0,
            new WorldPoint(3105, 9571, 0), new String[]{"Talk-to"}, new Rectangle(100, 100, 40, 40), null);
        NPC rat = proxyNpc(2854, 6, "Giant rat", 3,
            new WorldPoint(3106, 9571, 0), new String[]{"Attack"}, new Rectangle(200, 200, 20, 20), null);

        GameObject coffin = proxyGameObject(1001, 2145, new WorldPoint(3105, 9572, 0), new Rectangle(110, 110, 30, 30));
        GameObject staticWall = proxyGameObject(1002, 9001, new WorldPoint(3105, 9572, 0), new Rectangle(10, 10, 10, 10));
        GameObject door = proxyGameObject(1003, 23972, new WorldPoint(3107, 9571, 0), new Rectangle(300, 100, 20, 40));

        TileItem coins = (TileItem) Proxy.newProxyInstance(
            TileItem.class.getClassLoader(),
            new Class<?>[]{TileItem.class},
            (p, m, a) -> {
                if ("getId".equals(m.getName())) return 995;
                if ("getQuantity".equals(m.getName())) return 25;
                return defaultValue(m.getReturnType());
            }
        );

        Tile[][] planeTiles = new Tile[16][16];
        planeTiles[5][2] = proxyTile(new WorldPoint(3105, 9572, 0), new GameObject[]{coffin, staticWall}, Collections.singletonList(coins));
        planeTiles[7][1] = proxyTile(new WorldPoint(3107, 9571, 0), new GameObject[]{door}, Collections.emptyList());

        Scene scene = (Scene) Proxy.newProxyInstance(
            Scene.class.getClassLoader(),
            new Class<?>[]{Scene.class},
            (p, m, a) -> "getTiles".equals(m.getName()) ? new Tile[][][]{planeTiles} : defaultValue(m.getReturnType())
        );

        WorldView view = proxyWorldView(3100, 9570, 0, Arrays.asList(sedridor, rat), scene);
        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return playerWp;
                if ("getWorldView".equals(m.getName())) return view;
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
                    case "getTickCount": return 100;
                    case "getLocalPlayer": return local;
                    case "getTopLevelWorldView": return view;
                    case "getMouseCanvasPosition": return new Point(115, 115);
                    case "getViewportXOffset": return 0;
                    case "getViewportYOffset": return 0;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    case "getObjectDefinition":
                        int oid = (Integer) a[0];
                        if (oid == 2145) return proxyObjectComp("Coffin", new String[]{"Search", "Close"});
                        if (oid == 9001) return proxyObjectComp("Stone wall", new String[]{null, null});
                        if (oid == 23972) return proxyObjectComp("Door", new String[]{"Open"});
                        return null;
                    case "getItemDefinition":
                        return (ItemComposition) Proxy.newProxyInstance(
                            ItemComposition.class.getClassLoader(),
                            new Class<?>[]{ItemComposition.class},
                            (ip, im, ia) -> {
                                if ("getName".equals(im.getName())) return "Coins";
                                if ("getHaPrice".equals(im.getName())) return 1;
                                return defaultValue(im.getReturnType());
                            }
                        );
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        // Default actionable=true skips staticWall (9001), keeps coffin & door, sets pointer_in_hull
        JsonObject actionableRes = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, true, null, null, 64));
        assertFalse(actionableRes.get("cache_hit").getAsBoolean());
        assertTrue(actionableRes.get("build_us").getAsLong() >= 0L);
        assertEquals(2, actionableRes.getAsJsonArray("npcs").size());
        assertEquals(2, actionableRes.getAsJsonArray("objects").size());
        assertEquals(1, actionableRes.getAsJsonArray("ground_items").size());
        assertEquals(1, actionableRes.getAsJsonArray("ground_items").get(0).getAsJsonObject().get("ha_price").getAsInt());
        assertTrue(actionableRes.getAsJsonArray("npcs").get(0).getAsJsonObject().get("pointer_in_hull").getAsBoolean());
        assertFalse(actionableRes.getAsJsonArray("npcs").get(1).getAsJsonObject().get("pointer_in_hull").getAsBoolean());
        assertTrue(actionableRes.getAsJsonArray("objects").get(0).getAsJsonObject().get("pointer_in_hull").getAsBoolean());

        // actionable=false includes staticWall (9001)
        JsonObject allRes = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, false, null, null, 64));
        assertEquals(3, allRes.getAsJsonArray("objects").size());

        // Substring name filter finds Archmage Sedridor from "sedridor"
        JsonObject nameRes = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, true, "sedridor", null, 64));
        assertEquals(1, nameRes.getAsJsonArray("npcs").size());
        assertEquals("Archmage Sedridor", nameRes.getAsJsonArray("npcs").get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(0, nameRes.getAsJsonArray("objects").size());
        assertEquals(0, nameRes.getAsJsonArray("ground_items").size());

        // Exact tile filter isolates door at (3107, 9571, 0)
        JsonObject tileRes = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, true, null, new int[]{3107, 9571, 0}, 64));
        assertEquals(0, tileRes.getAsJsonArray("npcs").size());
        assertEquals(1, tileRes.getAsJsonArray("objects").size());
        assertEquals(23972, tileRes.getAsJsonArray("objects").get(0).getAsJsonObject().get("id").getAsInt());

        // Limit cap enforces per-list max
        JsonObject limited = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, true, null, null, 1));
        assertEquals(1, limited.getAsJsonArray("npcs").size());
        assertEquals(1, limited.getAsJsonArray("objects").size());
    }

    @Test
    void computesGuaranteedInteriorHullPointsForDiagonalPolygonAndViewport()
    {
        // Diagonal diamond/rhombus convex polygon (non-axis-aligned)
        Polygon diamond = new Polygon(
            new int[]{200, 260, 200, 140},
            new int[]{100, 180, 260, 180},
            4
        );
        Rectangle viewport = new Rectangle(4, 4, 512, 334);

        JsonArray pts = SnapshotBuilder.computeHullPoints(diamond, viewport, null);
        assertTrue(pts.size() >= 3 && pts.size() <= 5, "Expected 3-5 interior hull points, got " + pts.size());
        for (int i = 0; i < pts.size(); i++)
        {
            JsonArray p = pts.get(i).getAsJsonArray();
            int x = p.get(0).getAsInt();
            int y = p.get(1).getAsInt();
            assertTrue(diamond.contains(x, y), "Point (" + x + "," + y + ") must lie strictly inside polygon");
            assertTrue(viewport.contains(x, y), "Point (" + x + "," + y + ") must lie inside viewport");
        }
        assertTrue(SnapshotBuilder.isInViewport(viewport, null, pts));

        // Off-screen polygon produces empty hull_points and in_viewport=false
        Polygon offscreen = new Polygon(
            new int[]{700, 760, 700, 640},
            new int[]{400, 460, 520, 460},
            4
        );
        JsonArray offPts = SnapshotBuilder.computeHullPoints(offscreen, viewport, null);
        assertEquals(0, offPts.size());
        assertFalse(SnapshotBuilder.isInViewport(viewport, SnapshotBuilder.pair(700, 460), offPts));

        // Null hull falls back cleanly to [canvas_point]
        JsonArray fallback = SnapshotBuilder.computeHullPoints(null, viewport, SnapshotBuilder.pair(120, 150));
        assertEquals(1, fallback.size());
        assertEquals(120, fallback.get(0).getAsJsonArray().get(0).getAsInt());
        assertEquals(150, fallback.get(0).getAsJsonArray().get(1).getAsInt());
        assertTrue(SnapshotBuilder.isInViewport(viewport, SnapshotBuilder.pair(120, 150), fallback));
    }

    @Test
    void entitiesExposeMotionOrientationDistanceAndAscendingDistanceOrder()
    {
        WorldPoint playerWp = new WorldPoint(3200, 3200, 0);
        // Farther NPC added first in view.npcs() — should be sorted AFTER closer NPCs before limit
        NPC farNpc = proxyNpcFull(100, 1, "Far Guard", 21, new WorldPoint(3206, 3200, 0),
            new String[]{"Attack"}, new Rectangle(700, 450, 30, 30), null, 808, 808, 1024);
        // Moving via pose animation (819 != 808), distance 3
        NPC poseMovingNpc = proxyNpcFull(101, 2, "Archmage Sedridor", 0, new WorldPoint(3203, 3201, 0),
            new String[]{"Talk-to"}, new Rectangle(120, 120, 40, 40), null, 819, 808, 512);
        // Moving via previous-tick tile delta (pose idle 808==808, prevTile was (3200, 3202, 0)), distance 1
        NPC tileMovingNpc = proxyNpcFull(102, 3, "Hans", 0, new WorldPoint(3201, 3201, 0),
            new String[]{"Talk-to"}, new Rectangle(220, 160, 36, 36), null, 808, 808, 1536);

        GameObject farDoor = proxyGameObject(2001, 23972, new WorldPoint(3205, 3200, 0), new Rectangle(300, 150, 20, 40));
        GameObject nearDoor = proxyGameObject(2002, 23973, new WorldPoint(3201, 3200, 0), new Rectangle(150, 150, 20, 40));

        Tile[][] planeTiles = new Tile[16][16];
        planeTiles[5][0] = proxyTile(new WorldPoint(3205, 3200, 0), new GameObject[]{farDoor}, Collections.emptyList());
        planeTiles[1][0] = proxyTile(new WorldPoint(3201, 3200, 0), new GameObject[]{nearDoor}, Collections.emptyList());

        Scene scene = (Scene) Proxy.newProxyInstance(
            Scene.class.getClassLoader(),
            new Class<?>[]{Scene.class},
            (p, m, a) -> "getTiles".equals(m.getName()) ? new Tile[][][]{planeTiles} : defaultValue(m.getReturnType())
        );

        WorldView view = proxyWorldView(3200, 3200, 0, Arrays.asList(farNpc, poseMovingNpc, tileMovingNpc), scene);
        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return playerWp;
                if ("getWorldView".equals(m.getName())) return view;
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
                    case "getTickCount": return 200;
                    case "getLocalPlayer": return local;
                    case "getTopLevelWorldView": return view;
                    case "getViewportXOffset": return 0;
                    case "getViewportYOffset": return 0;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    case "getObjectDefinition": return proxyObjectComp("Door", new String[]{"Open"});
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        Map<Integer, WorldPoint> prevTiles = new HashMap<>();
        prevTiles.put(1, new WorldPoint(3206, 3200, 0)); // unchanged
        prevTiles.put(2, new WorldPoint(3203, 3201, 0)); // unchanged tile, moving pose
        prevTiles.put(3, new WorldPoint(3200, 3202, 0)); // tile changed!

        // Full query checks ordering, motion, orientation, in_viewport, hull_points
        JsonObject all = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, true, null, null, 64), prevTiles);
        JsonArray npcs = all.getAsJsonArray("npcs");
        assertEquals(3, npcs.size());

        JsonObject first = npcs.get(0).getAsJsonObject();
        assertEquals("Hans", first.get("name").getAsString());
        assertEquals(1, first.get("distance").getAsInt());
        assertEquals(1536, first.get("orientation").getAsInt());
        assertTrue(first.get("is_moving").getAsBoolean(), "Previous-tick tile delta should set is_moving=true");
        assertTrue(first.get("in_viewport").getAsBoolean());
        assertTrue(first.getAsJsonArray("hull_points").size() >= 3);

        JsonObject second = npcs.get(1).getAsJsonObject();
        assertEquals("Archmage Sedridor", second.get("name").getAsString());
        assertEquals(3, second.get("distance").getAsInt());
        assertEquals(512, second.get("orientation").getAsInt());
        assertTrue(second.get("is_moving").getAsBoolean(), "Non-idle pose animation should set is_moving=true");
        assertTrue(second.get("in_viewport").getAsBoolean());

        JsonObject third = npcs.get(2).getAsJsonObject();
        assertEquals("Far Guard", third.get("name").getAsString());
        assertEquals(6, third.get("distance").getAsInt());
        assertFalse(third.get("is_moving").getAsBoolean());
        assertFalse(third.get("in_viewport").getAsBoolean(), "Off-screen NPC should report in_viewport=false");

        JsonArray objs = all.getAsJsonArray("objects");
        assertEquals(2, objs.size());
        assertEquals(23973, objs.get(0).getAsJsonObject().get("id").getAsInt());
        assertEquals(1, objs.get(0).getAsJsonObject().get("distance").getAsInt());
        assertTrue(objs.get(0).getAsJsonObject().getAsJsonArray("hull_points").size() >= 3);
        assertEquals(23972, objs.get(1).getAsJsonObject().get("id").getAsInt());
        assertEquals(5, objs.get(1).getAsJsonObject().get("distance").getAsInt());

        // Limit=1 returns the CLOSEST entity (not first scanned!)
        JsonObject closestOnly = SnapshotBuilder.buildEntities(
            client, new RpcHttpServer.EntityQuery(10, true, null, null, 1), prevTiles);
        assertEquals("Hans", closestOnly.getAsJsonArray("npcs").get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(23973, closestOnly.getAsJsonArray("objects").get(0).getAsJsonObject().get("id").getAsInt());
    }

    @Test
    void slicesCollisionGridInRowMajorOrderWithBoundsClamping()
    {
        int[][] flags = new int[5][5];
        for (int sx = 0; sx < 5; sx++)
        {
            for (int sy = 0; sy < 5; sy++)
            {
                flags[sx][sy] = sx * 10 + sy;
            }
        }

        JsonObject grid = SnapshotBuilder.sliceCollisionGrid(55, flags, 3200, 3200, 5, 5, 3201, 3201, 0, 2);
        assertEquals(3200, grid.getAsJsonArray("origin").get(0).getAsInt());
        assertEquals(3200, grid.getAsJsonArray("origin").get(1).getAsInt());
        assertEquals(4, grid.get("width").getAsInt());
        assertEquals(4, grid.get("height").getAsInt());
        assertEquals(0, grid.get("plane").getAsInt());

        JsonArray rows = grid.getAsJsonArray("flags");
        assertEquals(4, rows.size());
        assertEquals(32, rows.get(2).getAsJsonArray().get(3).getAsInt());
        assertEquals(10, rows.get(0).getAsJsonArray().get(1).getAsInt());
    }

    @Test
    void computesInventoryDeltasAndDialogueSerializationCleanly()
    {
        Map<Integer, Integer> prev = new HashMap<>();
        prev.put(995, 100);
        prev.put(379, 3);

        Map<Integer, Integer> next = new HashMap<>();
        next.put(995, 150);
        next.put(561, 10);

        JsonArray deltas = RuneLiteRpcPlugin.computeItemDeltas(prev, next);
        assertEquals(3, deltas.size());

        JsonObject dlg = SnapshotBuilder.buildDialogueObject(
            true,
            "Cook",
            "Can you help me bake a cake?",
            Arrays.asList("Yes, I'd love to.", "Not right now.")
        );
        assertTrue(dlg.get("open").getAsBoolean());
        assertEquals("Cook", dlg.get("speaker").getAsString());
        assertEquals(2, dlg.getAsJsonArray("options").size());
        assertEquals("Hello World", SnapshotBuilder.sanitizeText("<col=ff0000>Hello</col> <shad>World</shad>"));
        assertNotNull(SnapshotBuilder.interiorPoint(new Rectangle(10, 10, 40, 40), new Rectangle(0, 0, 100, 100)));
        assertEquals("walk", SnapshotBuilder.classifyMenuKind(MenuAction.WALK));
        assertEquals("object", SnapshotBuilder.classifyMenuKind(MenuAction.GAME_OBJECT_FIRST_OPTION));
        assertEquals("item", SnapshotBuilder.classifyMenuKind(MenuAction.GROUND_ITEM_FIRST_OPTION));
        assertEquals("widget", SnapshotBuilder.classifyMenuKind(MenuAction.CC_OP));
    }

    @Test
    void dialogueFastSkipCoversAllWidgetGroupsPleaseWaitOptionsAndHashTransitions()
    {
        // 1. Closed dialogue
        Client closedClient = proxyDialogueClient(Collections.emptyMap(), Collections.emptyMap());
        JsonObject closed = SnapshotBuilder.buildDialogue(closedClient);
        assertFalse(closed.get("open").getAsBoolean());
        assertEquals("closed", closed.get("kind").getAsString());
        assertTrue(closed.get("widget_group").isJsonNull());
        assertFalse(closed.get("is_please_wait").getAsBoolean());
        assertTrue(closed.get("continue_box").isJsonNull());
        assertEquals(0, closed.getAsJsonArray("option_items").size());
        assertTrue(closed.get("dialogue_hash").isJsonNull());

        // 2. DIALOG_NPC (231) continue state with continue_box + 12-char SHA-256 hash
        Map<Integer, Widget> npcComps = new HashMap<>();
        npcComps.put(ComponentID.DIALOG_NPC_NAME, proxyWidget("Archmage Sedridor", false));
        npcComps.put(ComponentID.DIALOG_NPC_TEXT, proxyWidget("Welcome to the Wizards' Tower.", false));
        Map<String, Widget> npcGroup = new HashMap<>();
        npcGroup.put("231:5", proxyWidgetWithBounds("Click here to continue", false, new Rectangle(120, 440, 260, 20), null));
        JsonObject npcCont = SnapshotBuilder.buildDialogue(proxyDialogueClient(npcComps, npcGroup));
        assertTrue(npcCont.get("open").getAsBoolean());
        assertEquals("continue", npcCont.get("kind").getAsString());
        assertEquals(231, npcCont.get("widget_group").getAsInt());
        assertFalse(npcCont.get("is_please_wait").getAsBoolean());
        assertEquals("Archmage Sedridor", npcCont.get("speaker").getAsString());
        assertEquals("Welcome to the Wizards' Tower.", npcCont.get("text").getAsString());
        assertEquals(440, npcCont.getAsJsonArray("continue_box").get(1).getAsInt());
        String contHash = npcCont.get("dialogue_hash").getAsString();
        assertEquals(12, contHash.length());
        assertTrue(contHash.matches("[0-9a-f]{12}"));

        // 3. DIALOG_NPC (231) "Please wait..." transition changes kind and dialogue_hash
        Map<String, Widget> npcWaitGroup = new HashMap<>();
        npcWaitGroup.put("231:5", proxyWidgetWithBounds("Please wait...", false, new Rectangle(120, 440, 260, 20), null));
        JsonObject npcWait = SnapshotBuilder.buildDialogue(proxyDialogueClient(npcComps, npcWaitGroup));
        assertTrue(npcWait.get("open").getAsBoolean());
        assertEquals("please_wait", npcWait.get("kind").getAsString());
        assertTrue(npcWait.get("is_please_wait").getAsBoolean());
        assertEquals(231, npcWait.get("widget_group").getAsInt());
        assertNotEquals(contHash, npcWait.get("dialogue_hash").getAsString());

        // 4. DIALOG_OPTION (219) with numbered option_items + bounds
        Widget optTitle = proxyWidget("Select an Option", false);
        Widget opt1 = proxyWidgetWithBounds("I'm looking for a quest.", false, new Rectangle(100, 380, 300, 18), null);
        Widget opt2 = proxyWidgetWithBounds("Nothing, thanks.", false, new Rectangle(100, 400, 300, 18), null);
        Widget optParent = proxyWidgetWithBounds("", false, null, new Widget[]{optTitle, opt1, opt2});
        Map<Integer, Widget> optComps = new HashMap<>();
        optComps.put(ComponentID.DIALOG_OPTION_OPTIONS, optParent);
        JsonObject optsDlg = SnapshotBuilder.buildDialogue(proxyDialogueClient(optComps, Collections.emptyMap()));
        assertTrue(optsDlg.get("open").getAsBoolean());
        assertEquals("options", optsDlg.get("kind").getAsString());
        assertEquals(219, optsDlg.get("widget_group").getAsInt());
        assertEquals("Select an Option", optsDlg.get("text").getAsString());
        assertEquals(2, optsDlg.getAsJsonArray("options").size());
        JsonArray items = optsDlg.getAsJsonArray("option_items");
        assertEquals(2, items.size());
        assertEquals("1", items.get(0).getAsJsonObject().get("key").getAsString());
        assertEquals(1, items.get(0).getAsJsonObject().get("index").getAsInt());
        assertEquals("I'm looking for a quest.", items.get(0).getAsJsonObject().get("text").getAsString());
        assertEquals(380, items.get(0).getAsJsonObject().getAsJsonArray("box").get(1).getAsInt());
        assertEquals("2", items.get(1).getAsJsonObject().get("key").getAsString());
        assertEquals(400, items.get(1).getAsJsonObject().getAsJsonArray("box").get(1).getAsInt());

        // 5. MESSAGEBOX (229)
        Map<String, Widget> msgGroup = new HashMap<>();
        msgGroup.put("229:1", proxyWidget("You hand over the air talisman.", false));
        msgGroup.put("229:2", proxyWidgetWithBounds("Click here to continue", false, new Rectangle(110, 430, 240, 20), null));
        JsonObject msgBox = SnapshotBuilder.buildDialogue(proxyDialogueClient(Collections.emptyMap(), msgGroup));
        assertTrue(msgBox.get("open").getAsBoolean());
        assertEquals("continue", msgBox.get("kind").getAsString());
        assertEquals(229, msgBox.get("widget_group").getAsInt());
        assertEquals("You hand over the air talisman.", msgBox.get("text").getAsString());
        assertEquals(430, msgBox.getAsJsonArray("continue_box").get(1).getAsInt());

        // 6. LEVEL_UP (233)
        Map<String, Widget> lvlGroup = new HashMap<>();
        lvlGroup.put("233:1", proxyWidget("Congratulations, you just advanced a Cooking level.", false));
        lvlGroup.put("233:2", proxyWidget("Your Cooking level is now 5.", false));
        lvlGroup.put("233:3", proxyWidgetWithBounds("Click here to continue", false, new Rectangle(115, 435, 250, 20), null));
        JsonObject lvlDlg = SnapshotBuilder.buildDialogue(proxyDialogueClient(Collections.emptyMap(), lvlGroup));
        assertTrue(lvlDlg.get("open").getAsBoolean());
        assertEquals("continue", lvlDlg.get("kind").getAsString());
        assertEquals(233, lvlDlg.get("widget_group").getAsInt());
        assertEquals("Congratulations, you just advanced a Cooking level.", lvlDlg.get("speaker").getAsString());
        assertEquals("Your Cooking level is now 5.", lvlDlg.get("text").getAsString());
        assertEquals(435, lvlDlg.getAsJsonArray("continue_box").get(1).getAsInt());

        // 7. DIALOG_PLAYER (217) keeps generic "Player" speaker
        Map<Integer, Widget> playerComps = new HashMap<>();
        playerComps.put(ComponentID.DIALOG_PLAYER_TEXT, proxyWidget("Sure, I can help!", false));
        Map<String, Widget> playerGroup = new HashMap<>();
        playerGroup.put("217:5", proxyWidgetWithBounds("Click here to continue", false, new Rectangle(120, 440, 260, 20), null));
        JsonObject playerDlg = SnapshotBuilder.buildDialogue(proxyDialogueClient(playerComps, playerGroup));
        assertEquals(217, playerDlg.get("widget_group").getAsInt());
        assertEquals("Player", playerDlg.get("speaker").getAsString());
        assertEquals("continue", playerDlg.get("kind").getAsString());
    }

    @Test
    void inventoryRichSlotsTabsIdleTrackingAndXpDropsSerializeCleanly()
    {
        Item[] invItems = new Item[]{
            new Item(995, 15000),   // Coins (stackable)
            new Item(379, 1),       // Lobster (Eat, Drop)
            new Item(1512, 50)      // Noted logs (noted=true)
        };
        ItemContainer invContainer = proxyContainer(invItems);

        Widget[] slotWidgets = new Widget[28];
        slotWidgets[0] = proxyWidgetWithBounds("", false, new Rectangle(560, 210, 36, 32), null);
        slotWidgets[1] = proxyWidgetWithBounds("", false, new Rectangle(602, 210, 36, 32), null);
        slotWidgets[2] = proxyWidgetWithBounds("", false, new Rectangle(644, 210, 36, 32), null);
        Widget invContainerWidget = proxyWidgetWithDynamicChildren(slotWidgets);

        Map<Integer, Widget> widgets = new HashMap<>();
        widgets.put(ComponentID.INVENTORY_CONTAINER, invContainerWidget);
        widgets.put(InterfaceID.Toplevel.STONE0, proxyWidgetWithBounds("", false, new Rectangle(525, 168, 33, 36), null));
        widgets.put(InterfaceID.Toplevel.STONE3, proxyWidgetWithBounds("", false, new Rectangle(624, 168, 33, 36), null));
        widgets.put(InterfaceID.Toplevel.STONE5, proxyWidgetWithBounds("", false, new Rectangle(690, 168, 33, 36), null));
        widgets.put(InterfaceID.Toplevel.STONE6, proxyWidgetWithBounds("", false, new Rectangle(723, 168, 33, 36), null));

        Player idlePlayer = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return new WorldPoint(3222, 3218, 0);
                if ("getAnimation".equals(m.getName())) return -1;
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
                    case "getTickCount": return 555;
                    case "getWorld": return 301;
                    case "getLocalPlayer": return idlePlayer;
                    case "getItemContainer":
                        return a[0] == InventoryID.INVENTORY ? invContainer : null;
                    case "getItemDefinition":
                        int iid = (Integer) a[0];
                        if (iid == 995) return proxyItemComp("Coins", true, -1, new String[]{null, null, null, null, "Drop"});
                        if (iid == 379) return proxyItemComp("Lobster", false, -1, new String[]{"Eat", null, null, null, "Drop"});
                        if (iid == 1512) return proxyItemComp("Logs", true, 799, new String[]{null, null, null, null, "Drop"});
                        return null;
                    case "getWidget":
                        return (a.length == 1 && a[0] instanceof Integer) ? widgets.get(a[0]) : null;
                    case "getVarcIntValue":
                        return ((Integer) a[0]) == VarClientInt.INVENTORY_TAB ? 3 : 0;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject invOnly = SnapshotBuilder.buildInventoryOnly(client);
        assertEquals(3, invOnly.get("active_tab").getAsInt());
        JsonObject tabs = invOnly.getAsJsonObject("tabs");
        assertTrue(tabs.has("combat"));
        assertTrue(tabs.has("inventory"));
        assertTrue(tabs.has("prayer"));
        assertTrue(tabs.has("magic"));
        assertEquals(624, tabs.getAsJsonArray("inventory").get(0).getAsInt());

        JsonObject meta = invOnly.getAsJsonObject("inventory_meta");
        assertEquals(3, meta.get("used_slots").getAsInt());
        assertEquals(25, meta.get("free_slots").getAsInt());
        assertFalse(meta.get("is_full").getAsBoolean());
        assertFalse(meta.get("is_empty").getAsBoolean());

        JsonArray items = invOnly.getAsJsonArray("inventory");
        assertEquals(3, items.size());

        JsonObject coins = items.get(0).getAsJsonObject();
        assertEquals("Coins", coins.get("name").getAsString());
        assertTrue(coins.get("stackable").getAsBoolean());
        assertFalse(coins.get("noted").getAsBoolean());
        assertEquals(560, coins.getAsJsonArray("slot_box").get(0).getAsInt());

        JsonObject lobster = items.get(1).getAsJsonObject();
        assertEquals("Lobster", lobster.get("name").getAsString());
        assertFalse(lobster.get("stackable").getAsBoolean());
        assertEquals(2, lobster.getAsJsonArray("actions").size());
        assertEquals("Eat", lobster.getAsJsonArray("actions").get(0).getAsString());
        assertEquals(602, lobster.getAsJsonArray("slot_box").get(0).getAsInt());

        JsonObject notedLogs = items.get(2).getAsJsonObject();
        assertTrue(notedLogs.get("noted").getAsBoolean());
        assertTrue(notedLogs.get("stackable").getAsBoolean());

        // Idle player state & recent_xp_drops in snapshot + playerOnly
        JsonObject xpDrop = new JsonObject();
        xpDrop.addProperty("ts_ms", 1700000001000L);
        xpDrop.addProperty("tick", 554);
        xpDrop.addProperty("skill", "Woodcutting");
        xpDrop.addProperty("xp_delta", 25);
        xpDrop.addProperty("xp_total", 125);
        xpDrop.addProperty("level", 2);

        SnapshotBuilder.RuntimeState rt = new SnapshotBuilder.RuntimeState(
            SnapshotBuilder.BankCache.EMPTY,
            null,
            Collections.emptyList(),
            Collections.emptyList(),
            Collections.emptyList(),
            Collections.singletonList(xpDrop),
            4
        );
        JsonObject snap = SnapshotBuilder.buildSnapshot(client, rt);
        assertTrue(snap.getAsJsonObject("player").get("is_idle").getAsBoolean());
        assertEquals(4, snap.getAsJsonObject("player").get("idle_ticks").getAsInt());
        assertEquals(1, snap.getAsJsonArray("recent_xp_drops").size());
        assertEquals("Woodcutting", snap.getAsJsonArray("recent_xp_drops").get(0).getAsJsonObject().get("skill").getAsString());
        assertEquals(3, snap.get("active_tab").getAsInt());
        assertEquals(25, snap.getAsJsonObject("inventory_meta").get("free_slots").getAsInt());

        JsonObject playerOnly = SnapshotBuilder.buildPlayerOnly(client, 3);
        assertTrue(playerOnly.getAsJsonObject("player").get("is_idle").getAsBoolean());
        assertEquals(3, playerOnly.getAsJsonObject("player").get("idle_ticks").getAsInt());

        // StatChanged baseline skip + XP delta tracking in RuneLiteRpcPlugin
        RuneLiteRpcPlugin plugin = new RuneLiteRpcPlugin();
        plugin.onStatChanged(new StatChanged(Skill.MINING, 1000, 10, 10)); // initial login baseline -> skipped
        assertEquals(0, plugin.snapshotRuntimeState().getRecentXpDrops().size());
        plugin.onStatChanged(new StatChanged(Skill.MINING, 1035, 10, 10)); // +35 XP drop -> recorded!
        assertEquals(1, plugin.snapshotRuntimeState().getRecentXpDrops().size());
        JsonObject recorded = plugin.snapshotRuntimeState().getRecentXpDrops().get(0);
        assertEquals("Mining", recorded.get("skill").getAsString());
        assertEquals(35, recorded.get("xp_delta").getAsInt());
        assertEquals(1035, recorded.get("xp_total").getAsInt());
        assertDoesNotThrow(() -> plugin.onStatChanged(new StatChanged(Skill.OVERALL, 5000, 50, 50)));
        assertEquals(1, plugin.snapshotRuntimeState().getRecentXpDrops().size());
    }

    @Test
    void grandExchangeCoversOverviewOfferSetupAndSearchModesWithAll8Slots()
    {
        GrandExchangeOffer buyingOffer = (GrandExchangeOffer) Proxy.newProxyInstance(
            GrandExchangeOffer.class.getClassLoader(),
            new Class<?>[]{GrandExchangeOffer.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getState": return GrandExchangeOfferState.BUYING;
                    case "getItemId": return 561;
                    case "getTotalQuantity": return 200;
                    case "getQuantitySold": return 50;
                    case "getPrice": return 175L;
                    case "getSpent": return 8750L;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
        GrandExchangeOffer emptyOffer = (GrandExchangeOffer) Proxy.newProxyInstance(
            GrandExchangeOffer.class.getClassLoader(),
            new Class<?>[]{GrandExchangeOffer.class},
            (p, m, a) -> "getState".equals(m.getName()) ? GrandExchangeOfferState.EMPTY : defaultValue(m.getReturnType())
        );
        GrandExchangeOffer[] offers = new GrandExchangeOffer[]{
            buyingOffer, emptyOffer, emptyOffer, emptyOffer,
            emptyOffer, emptyOffer, emptyOffer, emptyOffer
        };

        ItemContainer invContainer = proxyContainer(new Item[]{
            new Item(995, 15000000),
            new Item(379, 1)
        });

        // Slot 0 (active) & Slot 1 (empty with explicit Create Buy/Sell actions) & Slot 2 (empty fallback children 3/4)
        Widget slot0 = proxyGeWidget("", "", 0, null, new Rectangle(30, 80, 110, 110), null);
        Widget slot1Buy = proxyGeWidget("", "", 0, new String[]{"Create Buy offer"}, new Rectangle(150, 110, 45, 45), null);
        Widget slot1Sell = proxyGeWidget("", "", 0, new String[]{"Create Sell offer"}, new Rectangle(200, 110, 45, 45), null);
        Widget slot1 = proxyGeWidget("", "", 0, null, new Rectangle(145, 80, 110, 110), new Widget[]{slot1Buy, slot1Sell});
        Widget[] slot2Children = new Widget[5];
        slot2Children[3] = proxyGeWidget("", "", 0, null, new Rectangle(265, 110, 45, 45), null);
        slot2Children[4] = proxyGeWidget("", "", 0, null, new Rectangle(315, 110, 45, 45), null);
        Widget slot2 = proxyGeWidget("", "", 0, null, new Rectangle(260, 80, 110, 110), slot2Children);

        Widget collectBtn = proxyGeWidget("Collect", "", 0, new String[]{"Collect to inventory"}, new Rectangle(400, 40, 80, 22), null);
        Widget geHeader = proxyGeWidget("Grand Exchange", "", 0, null, new Rectangle(20, 20, 480, 300), null);

        // 1. Overview mode
        Map<String, Widget> overviewWidgets = new HashMap<>();
        overviewWidgets.put("465:2", geHeader);
        overviewWidgets.put("465:6", collectBtn);
        overviewWidgets.put("465:7", slot0);
        overviewWidgets.put("465:8", slot1);
        overviewWidgets.put("465:9", slot2);

        Client overviewClient = proxyGeClient(offers, invContainer, overviewWidgets, Collections.emptyMap(), 0, "");
        JsonObject overview = SnapshotBuilder.buildGeOnly(overviewClient);
        assertTrue(overview.get("open").getAsBoolean());
        assertEquals("overview", overview.get("mode").getAsString());
        assertEquals(400, overview.getAsJsonArray("collect_box").get(0).getAsInt());
        assertEquals(15000000, overview.get("inventory_coins").getAsInt());

        JsonArray slots = overview.getAsJsonArray("slots");
        assertEquals(8, slots.size());
        JsonObject s0 = slots.get(0).getAsJsonObject();
        assertEquals("BUYING", s0.get("state").getAsString());
        assertEquals(561, s0.get("item_id").getAsInt());
        assertEquals("Nature rune", s0.get("item_name").getAsString());
        assertEquals(200, s0.get("total_qty").getAsInt());
        assertEquals(50, s0.get("qty_sold").getAsInt());
        assertEquals(175L, s0.get("price").getAsLong());
        assertEquals(8750L, s0.get("spent").getAsLong());
        assertEquals(30, s0.getAsJsonArray("slot_box").get(0).getAsInt());

        JsonObject s1 = slots.get(1).getAsJsonObject();
        assertEquals("EMPTY", s1.get("state").getAsString());
        assertEquals(150, s1.getAsJsonArray("buy_box").get(0).getAsInt());
        assertEquals(200, s1.getAsJsonArray("sell_box").get(0).getAsInt());

        JsonObject s2 = slots.get(2).getAsJsonObject();
        assertEquals(265, s2.getAsJsonArray("buy_box").get(0).getAsInt());
        assertEquals(315, s2.getAsJsonArray("sell_box").get(0).getAsInt());

        // 2. Offer setup mode (465:25..30 controls + confirm_box + back_box)
        Map<String, Widget> setupWidgets = new HashMap<>();
        setupWidgets.put("465:2", geHeader);
        setupWidgets.put("465:4", proxyGeWidget("Back", "", 0, new String[]{"Back"}, new Rectangle(35, 290, 40, 20), null));
        Widget plus100 = proxyGeWidget("+100", "", 0, new String[]{"+100"}, new Rectangle(120, 200, 35, 20), null);
        Widget plus5Pct = proxyGeWidget("+5%", "", 0, new String[]{"+5%"}, new Rectangle(320, 200, 35, 20), null);
        Widget guideBtn = proxyGeWidget("Guide price", "", 0, new String[]{"Guide price"}, new Rectangle(280, 200, 35, 20), null);
        Widget confirmBtn = proxyGeWidget("Confirm", "", 0, new String[]{"Confirm"}, new Rectangle(200, 260, 120, 35), null);
        setupWidgets.put("465:25", proxyGeWidget("", "", 0, null, new Rectangle(30, 180, 440, 120),
            new Widget[]{plus100, guideBtn, plus5Pct}));
        setupWidgets.put("465:29", confirmBtn);

        Client setupClient = proxyGeClient(offers, invContainer, setupWidgets, Collections.emptyMap(), 0, "");
        JsonObject setupRes = SnapshotBuilder.buildGeOnly(setupClient);
        assertTrue(setupRes.get("open").getAsBoolean());
        assertEquals("offer_setup", setupRes.get("mode").getAsString());
        JsonObject setupObj = setupRes.getAsJsonObject("setup");
        assertTrue(setupObj.get("active").getAsBoolean());
        assertEquals(200, setupObj.getAsJsonArray("confirm_box").get(0).getAsInt());
        assertEquals(35, setupObj.getAsJsonArray("back_box").get(0).getAsInt());
        assertTrue(setupObj.getAsJsonArray("controls").size() >= 4);

        // 3. Search mode (ComponentID.CHATBOX_GE_SEARCH_RESULTS + input_prompt)
        Widget hitRow = proxyGeWidget("", "", 0, new String[]{"Select"}, new Rectangle(20, 360, 150, 32), null);
        Widget hitLabel = proxyGeWidget("Nature rune", "", 0, null, new Rectangle(60, 368, 100, 16), null);
        Widget hitIcon = proxyGeWidget("", "", 561, null, new Rectangle(22, 362, 32, 28), null);
        Widget searchContainer = proxyGeWidget("", "", 0, null, new Rectangle(10, 350, 490, 110),
            new Widget[]{hitRow, hitLabel, hitIcon});
        Map<Integer, Widget> compWidgets = new HashMap<>();
        compWidgets.put(ComponentID.CHATBOX_GE_SEARCH_RESULTS, searchContainer);
        compWidgets.put(ComponentID.CHATBOX_TITLE, proxyWidget("What would you like to buy?", false));

        Client searchClient = proxyGeClient(offers, invContainer, setupWidgets, compWidgets, 14, "nature");
        JsonObject searchRes = SnapshotBuilder.buildGeOnly(searchClient);
        assertTrue(searchRes.get("open").getAsBoolean());
        assertEquals("search", searchRes.get("mode").getAsString());
        JsonArray hits = searchRes.getAsJsonArray("search_results");
        assertEquals(1, hits.size());
        assertEquals(561, hits.get(0).getAsJsonObject().get("item_id").getAsInt());
        assertEquals("Nature rune", hits.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(150, hits.get(0).getAsJsonObject().getAsJsonArray("box").get(2).getAsInt());
        assertTrue(searchRes.getAsJsonObject("input_prompt").get("open").getAsBoolean());
        assertEquals("nature", searchRes.getAsJsonObject("input_prompt").get("value").getAsString());
    }

    @Test
    void bankEndpointExtractsControlsVisibleItemsFilterAndWithdrawVarbits()
    {
        Widget visRune = proxyBankItemWidget(561, 400, "Nature rune", new Rectangle(60, 100, 36, 32));
        Widget visLobster = proxyBankItemWidget(379, 120, "Lobster", new Rectangle(108, 100, 36, 32));
        Widget scrolledOut = proxyBankItemWidget(562, 99, "Chaos rune", new Rectangle(60, 600, 36, 32)); // outside container bounds
        Widget itemContainer = proxyGeWidget("", "", 0, null, new Rectangle(50, 80, 400, 220),
            new Widget[]{visRune, visLobster, scrolledOut});

        Map<Integer, Widget> byComp = new HashMap<>();
        byComp.put(ComponentID.BANK_ITEM_CONTAINER, itemContainer);

        Map<String, Widget> byGroup = new HashMap<>();
        byGroup.put("12:13", itemContainer);
        byGroup.put("12:24", proxyGeWidget("Note", "", 0, new String[]{"Note"}, new Rectangle(210, 305, 45, 22), null));
        byGroup.put("12:28", proxyGeWidget("1", "", 0, new String[]{"Default quantity: 1"}, new Rectangle(260, 305, 25, 22), null));
        byGroup.put("12:30", proxyGeWidget("5", "", 0, new String[]{"Default quantity: 5"}, new Rectangle(288, 305, 25, 22), null));
        byGroup.put("12:32", proxyGeWidget("10", "", 0, new String[]{"Default quantity: 10"}, new Rectangle(316, 305, 25, 22), null));
        byGroup.put("12:34", proxyGeWidget("X", "", 0, new String[]{"Default quantity: X"}, new Rectangle(344, 305, 25, 22), null));
        byGroup.put("12:36", proxyGeWidget("All", "", 0, new String[]{"Default quantity: All"}, new Rectangle(372, 305, 30, 22), null));
        byGroup.put("12:40", proxyGeWidget("", "Search", 0, new String[]{"Search"}, new Rectangle(408, 300, 32, 32), null));
        byGroup.put("12:42", proxyGeWidget("", "", 0, new String[]{"Deposit inventory"}, new Rectangle(444, 300, 32, 32), null));
        byGroup.put("12:44", proxyGeWidget("", "", 0, new String[]{"Deposit worn items"}, new Rectangle(480, 300, 32, 32), null));
        byGroup.put("12:2", proxyGeWidget("", "", 0, new String[]{"Close"}, new Rectangle(485, 18, 22, 22), null));

        ItemContainer bankContainer = proxyContainer(new Item[]{
            new Item(561, 400),
            new Item(379, 120),
            new Item(562, 99),
            new Item(-1, 0)
        });

        Client bankClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 901;
                    case "getItemContainer":
                        return a[0] == InventoryID.BANK ? bankContainer : null;
                    case "getVarbitValue":
                        int vid = (Integer) a[0];
                        if (vid == 6590) return 4; // "all"
                        if (vid == 3958) return 1; // withdraw as note = true
                        return 0;
                    case "getWidget":
                        if (a.length == 1 && a[0] instanceof Integer) return byComp.get(a[0]);
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer) return byGroup.get(a[0] + ":" + a[1]);
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject bankAll = SnapshotBuilder.buildBankOnly(bankClient, null);
        assertTrue(bankAll.get("open").getAsBoolean());
        assertEquals("all", bankAll.get("withdraw_mode").getAsString());
        assertTrue(bankAll.get("withdraw_as_note").getAsBoolean());
        assertEquals(3, bankAll.get("total_items").getAsInt());

        // Scrolled-out item excluded; 2 visible items remain
        JsonArray vis = bankAll.getAsJsonArray("visible_items");
        assertEquals(2, vis.size());
        assertEquals(561, vis.get(0).getAsJsonObject().get("id").getAsInt());
        assertEquals(400, vis.get(0).getAsJsonObject().get("qty").getAsInt());
        assertEquals(60, vis.get(0).getAsJsonObject().getAsJsonArray("box").get(0).getAsInt());

        JsonObject controls = bankAll.getAsJsonObject("controls");
        assertEquals(444, controls.getAsJsonArray("deposit_inventory_box").get(0).getAsInt());
        assertEquals(480, controls.getAsJsonArray("deposit_equipment_box").get(0).getAsInt());
        assertEquals(408, controls.getAsJsonArray("search_box").get(0).getAsInt());
        assertEquals(485, controls.getAsJsonArray("close_box").get(0).getAsInt());
        assertEquals(210, controls.getAsJsonArray("note_toggle_box").get(0).getAsInt());
        assertEquals(260, controls.getAsJsonArray("qty_1_box").get(0).getAsInt());
        assertEquals(288, controls.getAsJsonArray("qty_5_box").get(0).getAsInt());
        assertEquals(316, controls.getAsJsonArray("qty_10_box").get(0).getAsInt());
        assertEquals(344, controls.getAsJsonArray("qty_x_box").get(0).getAsInt());
        assertEquals(372, controls.getAsJsonArray("qty_all_box").get(0).getAsInt());

        // ?name= filter matches only Nature rune
        JsonObject filtered = SnapshotBuilder.buildBankOnly(bankClient, "nature");
        assertEquals(1, filtered.getAsJsonArray("visible_items").size());
        assertEquals("Nature rune", filtered.getAsJsonArray("visible_items").get(0).getAsJsonObject().get("name").getAsString());

        assertEquals("1", SnapshotBuilder.decodeBankWithdrawMode(0));
        assertEquals("5", SnapshotBuilder.decodeBankWithdrawMode(1));
        assertEquals("10", SnapshotBuilder.decodeBankWithdrawMode(2));
        assertEquals("x", SnapshotBuilder.decodeBankWithdrawMode(3));
        assertEquals("all", SnapshotBuilder.decodeBankWithdrawMode(4));
    }

    @Test
    void makexEndpointAndSnapshotExtractWidget270ItemsAndSpaceDefault()
    {
        Map<String, Widget> byGroup = new HashMap<>();
        byGroup.put("270:0", proxyGeWidget("", "", 0, null, new Rectangle(10, 340, 490, 130), null));
        byGroup.put("270:5", proxyGeWidget("What would you like to cook?", "", 0, null, new Rectangle(120, 350, 260, 20), null));
        byGroup.put("270:14", proxyGeWidget("", "<col=ff9040>Lobster</col>", 379, new String[]{"Cook"}, new Rectangle(80, 385, 90, 65), null));
        byGroup.put("270:15", proxyGeWidget("", "Swordfish", 373, new String[]{"Cook"}, new Rectangle(190, 385, 90, 65), null));

        Client makexClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 902;
                    case "getWidget":
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer)
                        {
                            return byGroup.get(a[0] + ":" + a[1]);
                        }
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject mx = SnapshotBuilder.buildMakexOnly(makexClient);
        assertTrue(mx.get("open").getAsBoolean());
        assertEquals("What would you like to cook?", mx.get("title").getAsString());
        JsonArray items = mx.getAsJsonArray("items");
        assertEquals(2, items.size());

        JsonObject first = items.get(0).getAsJsonObject();
        assertEquals("1", first.get("key").getAsString());
        assertEquals(1, first.get("index").getAsInt());
        assertEquals(379, first.get("item_id").getAsInt());
        assertEquals("Lobster", first.get("name").getAsString());
        assertTrue(first.get("is_default_space").getAsBoolean());
        assertEquals(80, first.getAsJsonArray("box").get(0).getAsInt());

        JsonObject second = items.get(1).getAsJsonObject();
        assertEquals("2", second.get("key").getAsString());
        assertEquals(2, second.get("index").getAsInt());
        assertEquals(373, second.get("item_id").getAsInt());
        assertFalse(second.get("is_default_space").getAsBoolean());

        // Snapshot also includes compact makex block
        JsonObject snap = SnapshotBuilder.buildSnapshot(makexClient, SnapshotBuilder.RuntimeState.EMPTY);
        assertTrue(snap.getAsJsonObject("makex").get("open").getAsBoolean());
        assertEquals(2, snap.getAsJsonObject("makex").getAsJsonArray("items").size());
    }

    @Test
    void spellsPrayerCombatSpecAndGroundItemHaPriceSerializeCleanly()
    {
        Map<Integer, Widget> byComp = new HashMap<>();
        byComp.put(InterfaceID.Toplevel.STONE5, proxyWidgetWithBounds("", false, new Rectangle(690, 168, 33, 36), null));
        byComp.put(InterfaceID.Toplevel.STONE6, proxyWidgetWithBounds("", false, new Rectangle(723, 168, 33, 36), null));
        byComp.put(ComponentID.MINIMAP_QUICK_PRAYER_ORB, proxyWidgetWithBounds("", false, new Rectangle(518, 86, 56, 30), null));
        byComp.put(ComponentID.MINIMAP_SPEC_ORB, proxyWidgetWithBounds("", false, new Rectangle(548, 148, 56, 30), null));

        Map<String, Widget> byGroup = new HashMap<>();
        byGroup.put("218:40", proxyGeWidget("", "<col=00ff00>High Level Alchemy</col>", 0, null, new Rectangle(648, 310, 24, 24), null));
        byGroup.put("218:22", proxyGeWidget("", "Varrock Teleport", 0, null, new Rectangle(570, 250, 24, 24), null));
        byGroup.put("541:21", proxyGeWidget("", "Protect from Magic", 0, null, new Rectangle(565, 290, 34, 34), null));
        byGroup.put("541:23", proxyGeWidget("", "Protect from Melee", 0, null, new Rectangle(637, 290, 34, 34), null));

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 1002;
                    case "getRealSkillLevel":
                        return a[0] == Skill.MAGIC ? 60 : (a[0] == Skill.PRAYER ? 43 : 50);
                    case "getBoostedSkillLevel":
                        return a[0] == Skill.MAGIC ? 62 : (a[0] == Skill.PRAYER ? 38 : 50);
                    case "getVarbitValue":
                        int vid = (Integer) a[0];
                        if (vid == 4070) return 0; // standard spellbook
                        if (vid == 4103) return 1; // quick prayer active
                        return 0;
                    case "getVarpValue":
                        int vpid = (Integer) a[0];
                        if (vpid == 300) return 750; // 75% spec
                        if (vpid == 301) return 1;   // spec enabled
                        if (vpid == 172) return 0;   // auto-retaliate ON
                        return 0;
                    case "getVarcIntValue":
                        return ((Integer) a[0]) == VarClientInt.INVENTORY_TAB ? 6 : 0;
                    case "isPrayerActive":
                        return a[0] == Prayer.PROTECT_FROM_MELEE;
                    case "getWidget":
                        if (a.length == 1 && a[0] instanceof Integer) return byComp.get(a[0]);
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer) return byGroup.get(a[0] + ":" + a[1]);
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        // /v1/spells: alch cast at tick 1000 -> 3 ticks cooldown left at tick 1002
        JsonObject spells = SnapshotBuilder.buildSpellsOnly(client, 1000);
        assertEquals("standard", spells.get("spellbook").getAsString());
        assertEquals(60, spells.get("magic_level").getAsInt());
        assertEquals(62, spells.get("magic_boosted").getAsInt());
        assertTrue(spells.get("magic_tab_open").getAsBoolean());
        assertEquals(723, spells.getAsJsonArray("magic_tab_box").get(0).getAsInt());
        assertEquals(3, spells.get("alch_cooldown_ticks").getAsInt());
        assertEquals(2, spells.getAsJsonArray("spells").size());
        assertEquals("Varrock Teleport", spells.getAsJsonArray("spells").get(0).getAsJsonObject().get("name").getAsString());
        assertEquals("High Level Alchemy", spells.getAsJsonArray("spells").get(1).getAsJsonObject().get("name").getAsString());
        assertEquals(648, spells.getAsJsonArray("spells").get(1).getAsJsonObject().getAsJsonArray("box").get(0).getAsInt());
        assertEquals("ancient", SnapshotBuilder.decodeSpellbook(1));
        assertEquals("lunar", SnapshotBuilder.decodeSpellbook(2));
        assertEquals("arceuus", SnapshotBuilder.decodeSpellbook(3));

        // /v1/prayer
        JsonObject prayer = SnapshotBuilder.buildPrayerOnly(client);
        assertEquals(38, prayer.get("prayer_points").getAsInt());
        assertEquals(43, prayer.get("prayer_max").getAsInt());
        assertFalse(prayer.get("prayer_tab_open").getAsBoolean());
        assertEquals(690, prayer.getAsJsonArray("prayer_tab_box").get(0).getAsInt());
        assertTrue(prayer.get("quick_prayer_active").getAsBoolean());
        assertEquals(518, prayer.getAsJsonArray("quick_prayer_orb_box").get(0).getAsInt());
        assertEquals(1, prayer.getAsJsonArray("active_prayers").size());
        assertEquals("PROTECT_FROM_MELEE", prayer.getAsJsonArray("active_prayers").get(0).getAsString());
        JsonArray prayerList = prayer.getAsJsonArray("prayers");
        assertEquals(2, prayerList.size());
        assertFalse(prayerList.get(0).getAsJsonObject().get("active").getAsBoolean());
        assertTrue(prayerList.get(1).getAsJsonObject().get("active").getAsBoolean());

        // Combat spec + auto_retaliate in snapshot
        JsonObject snap = SnapshotBuilder.buildSnapshot(client, SnapshotBuilder.RuntimeState.EMPTY);
        JsonObject combat = snap.getAsJsonObject("combat");
        assertEquals(75, combat.get("special_attack_pct").getAsInt());
        assertTrue(combat.get("special_attack_enabled").getAsBoolean());
        assertEquals(548, combat.getAsJsonArray("spec_orb_box").get(0).getAsInt());
        assertTrue(combat.get("auto_retaliate").getAsBoolean());

        // Plugin tracks lastAlchTick on +65 Magic XP drop
        RuneLiteRpcPlugin plugin = new RuneLiteRpcPlugin();
        assertEquals(-1, plugin.getLastAlchTick());
        plugin.onStatChanged(new StatChanged(Skill.MAGIC, 200000, 56, 56)); // baseline
        plugin.onStatChanged(new StatChanged(Skill.MAGIC, 200065, 56, 56)); // +65 High Alch!
        assertEquals(0, plugin.getLastAlchTick());
    }

    @Test
    void equipmentEndpointAndSnapshotEnrichWornSlotsWithTeleportActionsAndHitboxes()
    {
        // 1. Logged-out payload shape
        JsonObject loggedOut = SnapshotBuilder.buildEquipmentOnly(null);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, loggedOut.get("schema").getAsString());
        assertFalse(loggedOut.get("logged_in").getAsBoolean());
        assertFalse(loggedOut.get("equipment_tab_open").getAsBoolean());
        assertTrue(loggedOut.get("equipment_tab_box").isJsonNull());
        assertEquals(0, loggedOut.getAsJsonArray("equipment").size());

        // 2. Canonical slot names for all 11 standard worn slots
        assertEquals("head", SnapshotBuilder.equipmentSlotName(0));
        assertEquals("cape", SnapshotBuilder.equipmentSlotName(1));
        assertEquals("amulet", SnapshotBuilder.equipmentSlotName(2));
        assertEquals("weapon", SnapshotBuilder.equipmentSlotName(3));
        assertEquals("body", SnapshotBuilder.equipmentSlotName(4));
        assertEquals("shield", SnapshotBuilder.equipmentSlotName(5));
        assertEquals("legs", SnapshotBuilder.equipmentSlotName(7));
        assertEquals("gloves", SnapshotBuilder.equipmentSlotName(9));
        assertEquals("boots", SnapshotBuilder.equipmentSlotName(10));
        assertEquals("ring", SnapshotBuilder.equipmentSlotName(12));
        assertEquals("ammo", SnapshotBuilder.equipmentSlotName(13));

        // 3. Logged-in with worn Glory(6) in amulet slot (2), Ring of dueling(8) in ring slot (12), and Rune arrows in ammo slot (13)
        Item[] worn = new Item[14];
        worn[0] = new Item(10828, 1);  // Helm of neitiznot
        worn[2] = new Item(11978, 1);  // Amulet of glory(6)
        worn[12] = new Item(2552, 1);  // Ring of dueling(8)
        worn[13] = new Item(892, 250); // Rune arrow
        ItemContainer eqContainer = proxyContainer(worn);

        Map<Integer, Widget> byComp = new HashMap<>();
        Map<String, Widget> byGroup = new HashMap<>();
        byComp.put(InterfaceID.Toplevel.STONE4, proxyGeWidget("", "", -1, null, new Rectangle(658, 168, 33, 36), null));

        // Amulet slot (387:17 / InterfaceID.Wornitems.SLOT2) has actions directly on the slot widget
        byComp.put(InterfaceID.Wornitems.SLOT2, proxyGeWidget(
            "", "Amulet of glory(6)", 11978,
            new String[]{"Remove", "Edgeville", "Karamja", "Draynor Village", "Al Kharid", null, "Examine"},
            new Rectangle(620, 240, 36, 36),
            null
        ));

        // Ring slot (387:24) exposes actions on a visible dynamic child inside the slot container
        Widget ringChild = proxyGeWidget(
            "", "Ring of dueling(8)", 2552,
            new String[]{"Remove", "Emir's Arena", "Castle Wars", "Ferox Enclave", "Examine"},
            new Rectangle(660, 360, 36, 36),
            null
        );
        byGroup.put("387:24", proxyGeWidget(
            "", "", -1, null, new Rectangle(660, 360, 36, 36), new Widget[]{ringChild}
        ));

        // Ammo slot (387:25) with Remove action and bounds
        byGroup.put("387:25", proxyGeWidget(
            "", "Rune arrow", 892, new String[]{"Remove"}, new Rectangle(660, 240, 36, 36), null
        ));

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 1400;
                    case "getWorld": return 330;
                    case "getVarcIntValue":
                        return ((Integer) a[0]) == VarClientInt.INVENTORY_TAB ? 4 : 0;
                    case "getItemContainer":
                        return a[0] == InventoryID.EQUIPMENT ? eqContainer : null;
                    case "getItemDefinition":
                        int iid = (Integer) a[0];
                        if (iid == 10828) return proxyItemComp("Helm of neitiznot", false, -1, null);
                        if (iid == 11978) return proxyItemComp("<col=ff9040>Amulet of glory(6)</col>", false, -1, null);
                        if (iid == 2552) return proxyItemComp("Ring of dueling(8)", false, -1, null);
                        if (iid == 892) return proxyItemComp("Rune arrow", true, -1, null);
                        return null;
                    case "getWidget":
                        if (a.length == 1 && a[0] instanceof Integer) return byComp.get(a[0]);
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer) return byGroup.get(a[0] + ":" + a[1]);
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject eqResp = SnapshotBuilder.buildEquipmentOnly(client);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, eqResp.get("schema").getAsString());
        assertEquals(1400, eqResp.get("tick").getAsInt());
        assertTrue(eqResp.get("logged_in").getAsBoolean());
        assertTrue(eqResp.get("equipment_tab_open").getAsBoolean());
        assertEquals(658, eqResp.getAsJsonArray("equipment_tab_box").get(0).getAsInt());

        JsonArray eq = eqResp.getAsJsonArray("equipment");
        assertEquals(4, eq.size());

        // Slot 0: head (no visible widget mocked -> empty actions, null slot_box)
        JsonObject head = eq.get(0).getAsJsonObject();
        assertEquals(0, head.get("slot").getAsInt());
        assertEquals("head", head.get("slot_name").getAsString());
        assertEquals(10828, head.get("id").getAsInt());
        assertEquals("Helm of neitiznot", head.get("name").getAsString());
        assertEquals(1, head.get("qty").getAsInt());
        assertEquals(0, head.getAsJsonArray("actions").size());
        assertTrue(head.get("slot_box").isJsonNull());

        // Slot 2: Amulet of glory(6) with teleport options and slot_box
        JsonObject amulet = eq.get(1).getAsJsonObject();
        assertEquals(2, amulet.get("slot").getAsInt());
        assertEquals("amulet", amulet.get("slot_name").getAsString());
        assertEquals(11978, amulet.get("id").getAsInt());
        assertEquals("Amulet of glory(6)", amulet.get("name").getAsString());
        assertEquals(1, amulet.get("qty").getAsInt());
        JsonArray gloryActions = amulet.getAsJsonArray("actions");
        assertEquals(6, gloryActions.size());
        assertEquals("Edgeville", gloryActions.get(1).getAsString());
        assertEquals("Draynor Village", gloryActions.get(3).getAsString());
        assertEquals(620, amulet.getAsJsonArray("slot_box").get(0).getAsInt());
        assertEquals(240, amulet.getAsJsonArray("slot_box").get(1).getAsInt());

        // Slot 12: Ring of dueling(8) via group 387:24 dynamic child
        JsonObject ring = eq.get(2).getAsJsonObject();
        assertEquals(12, ring.get("slot").getAsInt());
        assertEquals("ring", ring.get("slot_name").getAsString());
        assertEquals(2552, ring.get("id").getAsInt());
        assertEquals("Ring of dueling(8)", ring.get("name").getAsString());
        assertEquals(5, ring.getAsJsonArray("actions").size());
        assertEquals("Ferox Enclave", ring.getAsJsonArray("actions").get(3).getAsString());
        assertEquals(660, ring.getAsJsonArray("slot_box").get(0).getAsInt());
        assertEquals(360, ring.getAsJsonArray("slot_box").get(1).getAsInt());

        // Slot 13: Ammo stack
        JsonObject ammo = eq.get(3).getAsJsonObject();
        assertEquals(13, ammo.get("slot").getAsInt());
        assertEquals("ammo", ammo.get("slot_name").getAsString());
        assertEquals(892, ammo.get("id").getAsInt());
        assertEquals(250, ammo.get("qty").getAsInt());

        // Reused in buildSnapshot() with full backwards-compatibility (slot, id, qty) + enriched fields
        JsonObject snap = SnapshotBuilder.buildSnapshot(client, SnapshotBuilder.RuntimeState.EMPTY);
        JsonArray snapEq = snap.getAsJsonArray("equipment");
        assertEquals(4, snapEq.size());
        JsonObject snapAmulet = snapEq.get(1).getAsJsonObject();
        assertEquals(2, snapAmulet.get("slot").getAsInt());
        assertEquals("amulet", snapAmulet.get("slot_name").getAsString());
        assertEquals(11978, snapAmulet.get("id").getAsInt());
        assertEquals("Amulet of glory(6)", snapAmulet.get("name").getAsString());
        assertEquals(1, snapAmulet.get("qty").getAsInt());
        assertEquals("Edgeville", snapAmulet.getAsJsonArray("actions").get(1).getAsString());
        assertEquals(620, snapAmulet.getAsJsonArray("slot_box").get(0).getAsInt());
    }

    @Test
    void grandExchangeV035ExposesDraftTelemetryNamedBoxesCollectVariantsAndScrollClipping()
    {
        GrandExchangeOffer emptyOffer = (GrandExchangeOffer) Proxy.newProxyInstance(
            GrandExchangeOffer.class.getClassLoader(),
            new Class<?>[]{GrandExchangeOffer.class},
            (p, m, a) -> "getState".equals(m.getName()) ? GrandExchangeOfferState.EMPTY : defaultValue(m.getReturnType())
        );
        GrandExchangeOffer[] offers = new GrandExchangeOffer[]{
            emptyOffer, emptyOffer, emptyOffer, emptyOffer,
            emptyOffer, emptyOffer, emptyOffer, emptyOffer
        };
        ItemContainer invContainer = proxyContainer(new Item[]{new Item(995, 500000)});

        // 1. Staged-draft offer_setup with varp 1151, varbits 4396/4397/4398/4439, guide price 465:28,
        //    explicit named boxes, and duplicate -1/+1 controls
        Map<String, Widget> setupWidgets = new HashMap<>();
        setupWidgets.put("465:2", proxyGeWidget("Grand Exchange", "", 0, null, new Rectangle(20, 20, 480, 300), null));
        setupWidgets.put("465:4", proxyGeWidget("Back", "", 0, new String[]{"Back"}, new Rectangle(35, 276, 30, 23), null));
        Widget chooseItem = proxyGeWidget("", "", 0, new String[]{"Choose item"}, new Rectangle(82, 90, 40, 36), null);
        Widget qtyMinus1 = proxyGeWidget("-1", "", 0, new String[]{"-1"}, new Rectangle(32, 178, 20, 18), null);
        Widget qtyPlus1 = proxyGeWidget("+1", "", 0, new String[]{"+1"}, new Rectangle(214, 178, 20, 18), null);
        Widget enterQty = proxyGeWidget("...", "", 0, new String[]{"Enter quantity"}, new Rectangle(198, 195, 35, 35), null);
        Widget priceMinus1 = proxyGeWidget("-1", "", 0, new String[]{"-1"}, new Rectangle(244, 178, 20, 18), null);
        Widget pricePlus1 = proxyGeWidget("+1", "", 0, new String[]{"+1"}, new Rectangle(468, 178, 20, 18), null);
        Widget minus5Pct = proxyGeWidget("-5%", "", 0, new String[]{"-5%"}, new Rectangle(287, 195, 35, 35), null);
        Widget guideBtn = proxyGeWidget("Guide price", "", 0, new String[]{"Guide price"}, new Rectangle(328, 195, 35, 35), null);
        Widget enterPrice = proxyGeWidget("...", "", 0, new String[]{"Enter price"}, new Rectangle(369, 195, 35, 35), null);
        Widget plus5Pct = proxyGeWidget("+5%", "", 0, new String[]{"+5%"}, new Rectangle(410, 195, 35, 35), null);
        Widget priceText = proxyGeWidget("<col=ffb83f>1,250 coins</col>", "", 0, null, new Rectangle(260, 175, 180, 18), null);
        setupWidgets.put("465:26", proxyGeWidget("", "", 0, null, new Rectangle(30, 80, 450, 200),
            new Widget[]{chooseItem, qtyMinus1, qtyPlus1, enterQty, priceMinus1, pricePlus1,
                minus5Pct, guideBtn, enterPrice, plus5Pct, priceText}));
        setupWidgets.put("465:28", proxyGeWidget("<col=ffb83f>1,180 coins</col>", "", 0, null, new Rectangle(300, 120, 120, 18), null));
        setupWidgets.put("465:30", proxyGeWidget("Confirm", "", 0, new String[]{"Confirm"}, new Rectangle(184, 268, 152, 40), null));

        // 1a. Varbit 4398 > 0 takes precedence
        int[] vbPriceHolder = new int[]{1310};
        Client draftClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 1500;
                    case "getGrandExchangeOffers": return offers;
                    case "getItemContainer": return a[0] == InventoryID.INVENTORY ? invContainer : null;
                    case "getItemDefinition":
                        return ((Integer) a[0]) == 561 ? proxyItemComp("<col=ff9040>Nature rune</col>", true, -1, null) : null;
                    case "getVarpValue":
                        return ((Integer) a[0]) == 1151 ? 561 : 0;
                    case "getVarbitValue":
                        int vbid = (Integer) a[0];
                        if (vbid == 4396) return 200;
                        if (vbid == 4397) return 0; // buy
                        if (vbid == 4398) return vbPriceHolder[0];
                        if (vbid == 4439) return 3;
                        return 0;
                    case "getWidget":
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer)
                        {
                            return setupWidgets.get(a[0] + ":" + a[1]);
                        }
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject draftGe = SnapshotBuilder.buildGeOnly(draftClient);
        assertEquals("offer_setup", draftGe.get("mode").getAsString());
        JsonObject setup = draftGe.getAsJsonObject("setup");
        assertTrue(setup.get("active").getAsBoolean());
        assertEquals(561, setup.get("selected_item_id").getAsInt());
        assertEquals("Nature rune", setup.get("selected_item_name").getAsString());
        assertEquals("buy", setup.get("offer_type").getAsString());
        assertEquals(3, setup.get("selected_slot").getAsInt());
        assertEquals(200, setup.get("offer_qty").getAsInt());
        assertEquals(200, setup.get("current_qty").getAsInt());
        assertEquals(1310, setup.get("offer_price").getAsInt());
        assertEquals(1310, setup.get("current_price").getAsInt());
        assertEquals(1180, setup.get("guide_price").getAsInt());
        assertEquals(262000L, setup.get("total_cost").getAsLong());
        assertEquals(82, setup.getAsJsonArray("choose_item_box").get(0).getAsInt());
        assertEquals(198, setup.getAsJsonArray("qty_input_box").get(0).getAsInt());
        assertEquals(369, setup.getAsJsonArray("price_input_box").get(0).getAsInt());
        assertEquals(410, setup.getAsJsonArray("price_plus_5_box").get(0).getAsInt());
        assertEquals(287, setup.getAsJsonArray("price_minus_5_box").get(0).getAsInt());
        assertEquals(328, setup.getAsJsonArray("guide_price_box").get(0).getAsInt());
        assertEquals(184, setup.getAsJsonArray("confirm_box").get(0).getAsInt());
        assertEquals(35, setup.getAsJsonArray("back_box").get(0).getAsInt());
        assertTrue(setup.getAsJsonArray("controls").size() >= 10);

        // 1b. When varbit 4398 == 0, fallback parses "1,250 coins" from visible 465:26 child text
        vbPriceHolder[0] = 0;
        JsonObject fallbackGe = SnapshotBuilder.buildGeOnly(draftClient);
        JsonObject fallbackSetup = fallbackGe.getAsJsonObject("setup");
        assertEquals(1250, fallbackSetup.get("offer_price").getAsInt());
        assertEquals(1250, fallbackSetup.get("current_price").getAsInt());
        assertEquals(250000L, fallbackSetup.get("total_cost").getAsLong());

        // 2. Collect-to-inventory / Collect-to-bank variants (465:6) + offer_status per-slot 465:24 collect boxes
        Widget collectInvChild = proxyGeWidget("Collect to inventory", "", 0,
            new String[]{"Collect to inventory"}, new Rectangle(390, 42, 82, 20), null);
        Widget collectBankChild = proxyGeWidget("Collect to bank", "", 0,
            new String[]{"Collect to bank"}, new Rectangle(390, 64, 82, 20), null);
        Widget collectRoot = proxyGeWidget("", "", 0, null, new Rectangle(388, 40, 86, 46),
            new Widget[]{collectInvChild, collectBankChild});
        Widget detailsItemSlot = proxyBankItemWidget(561, 200, "Nature rune", new Rectangle(290, 260, 36, 36));
        Widget detailsCollect = proxyGeWidget("", "", 0, null, new Rectangle(285, 255, 120, 46),
            new Widget[]{detailsItemSlot});

        Map<String, Widget> statusWidgets = new HashMap<>();
        statusWidgets.put("465:2", proxyGeWidget("Grand Exchange", "", 0, null, new Rectangle(20, 20, 480, 300), null));
        statusWidgets.put("465:4", proxyGeWidget("Back", "", 0, new String[]{"Back"}, new Rectangle(35, 276, 30, 23), null));
        statusWidgets.put("465:6", collectRoot);
        statusWidgets.put("465:15", proxyGeWidget("Offer status", "", 0, null, new Rectangle(30, 80, 440, 180), null));
        statusWidgets.put("465:24", detailsCollect);

        Client statusClient = proxyGeClient(offers, invContainer, statusWidgets, Collections.emptyMap(), 0, "");
        JsonObject statusGe = SnapshotBuilder.buildGeOnly(statusClient);
        assertEquals("offer_status", statusGe.get("mode").getAsString());
        assertEquals(42, statusGe.getAsJsonArray("collect_to_inv_box").get(1).getAsInt());
        assertEquals(64, statusGe.getAsJsonArray("collect_to_bank_box").get(1).getAsInt());
        JsonArray slotCollects = statusGe.getAsJsonArray("slot_collect_boxes");
        assertEquals(1, slotCollects.size());
        assertEquals(561, slotCollects.get(0).getAsJsonObject().get("item_id").getAsInt());
        assertEquals("Nature rune", slotCollects.get(0).getAsJsonObject().get("item_name").getAsString());
        assertEquals(200, slotCollects.get(0).getAsJsonObject().get("qty").getAsInt());
        assertEquals(290, slotCollects.get(0).getAsJsonObject().getAsJsonArray("box").get(0).getAsInt());

        // 3. Scroll-clipped CHATBOX_GE_SEARCH_RESULTS (162:53) against visible 162:49 (MES_LAYER_SCROLLAREA)
        Widget scrollArea = proxyGeWidget("", "", 0, null, new Rectangle(10, 370, 480, 90), null);
        // Hit 0: scrolled ABOVE viewport (y=320..352) -> MUST be skipped
        Widget offTopRow = proxyGeWidget("", "", 0, new String[]{"Select"}, new Rectangle(16, 320, 150, 32), null);
        Widget offTopLbl = proxyGeWidget("Air rune", "", 0, null, new Rectangle(52, 326, 100, 16), null);
        Widget offTopIco = proxyGeWidget("", "", 556, null, new Rectangle(18, 322, 32, 28), null);
        // Hit 1: cleanly INSIDE viewport (y=380..412) -> MUST be kept with visible_in_scroll=true
        Widget inViewRow = proxyGeWidget("", "", 0, new String[]{"Select"}, new Rectangle(16, 380, 150, 32), null);
        Widget inViewLbl = proxyGeWidget("Nature rune", "", 0, null, new Rectangle(52, 386, 100, 16), null);
        Widget inViewIco = proxyGeWidget("", "", 561, null, new Rectangle(18, 382, 32, 28), null);
        // Hit 2: scrolled BELOW viewport (y=470..502) -> MUST be skipped
        Widget offBotRow = proxyGeWidget("", "", 0, new String[]{"Select"}, new Rectangle(16, 470, 150, 32), null);
        Widget offBotLbl = proxyGeWidget("Law rune", "", 0, null, new Rectangle(52, 476, 100, 16), null);
        Widget offBotIco = proxyGeWidget("", "", 563, null, new Rectangle(18, 472, 32, 28), null);

        Widget searchContainer = proxyGeWidget("", "", 0, null, new Rectangle(10, 320, 480, 200),
            new Widget[]{offTopRow, offTopLbl, offTopIco, inViewRow, inViewLbl, inViewIco, offBotRow, offBotLbl, offBotIco});

        Map<Integer, Widget> searchComps = new HashMap<>();
        searchComps.put(ComponentID.CHATBOX_GE_SEARCH_RESULTS, searchContainer);
        searchComps.put(InterfaceID.Chatbox.MES_LAYER_SCROLLAREA, scrollArea);
        searchComps.put(ComponentID.CHATBOX_TITLE, proxyWidget("What would you like to buy?", false));

        Client searchClient = proxyGeClient(offers, invContainer, setupWidgets, searchComps, 14, "rune");
        JsonObject searchGe = SnapshotBuilder.buildGeOnly(searchClient);
        assertEquals("search", searchGe.get("mode").getAsString());
        JsonArray clippedHits = searchGe.getAsJsonArray("search_results");
        assertEquals(1, clippedHits.size(), "Scrolled-off search rows must be filtered out against 162:49");
        JsonObject hit0 = clippedHits.get(0).getAsJsonObject();
        assertEquals(0, hit0.get("index").getAsInt());
        assertEquals(561, hit0.get("item_id").getAsInt());
        assertEquals("Nature rune", hit0.get("name").getAsString());
        assertTrue(hit0.get("visible_in_scroll").getAsBoolean());
        assertEquals(16, hit0.getAsJsonArray("box").get(0).getAsInt());
        assertEquals(380, hit0.getAsJsonArray("box").get(1).getAsInt());
        assertEquals(150, hit0.getAsJsonArray("box").get(2).getAsInt());
        assertEquals(32, hit0.getAsJsonArray("box").get(3).getAsInt());
    }

    @Test
    void v036PohBankTabsInventoryShiftDropAndUiModalsSerializeCleanly()
    {
        // 1. PoH House Board (52)
        Widget hostName0 = proxyGeWidget("W330Host", "", 0, null, new Rectangle(40, 110, 90, 16), null);
        Widget hostName1 = proxyGeWidget("BasicHost", "", 0, null, new Rectangle(40, 130, 90, 16), null);
        Widget altar0 = proxyGeWidget("Y", "", 0, null, new Rectangle(180, 110, 20, 16), null);
        Widget altar1 = proxyGeWidget("-", "", 0, null, new Rectangle(180, 130, 20, 16), null);
        Widget nexus0 = proxyGeWidget("Crystalline", "", 0, null, new Rectangle(210, 110, 40, 16), null);
        Widget nexus1 = proxyGeWidget("-", "", 0, null, new Rectangle(210, 130, 40, 16), null);
        Widget glory0 = proxyGeWidget("Ornate", "", 0, null, new Rectangle(260, 110, 40, 16), null);
        Widget glory1 = proxyGeWidget("-", "", 0, null, new Rectangle(260, 130, 40, 16), null);
        Widget pool0 = proxyGeWidget("Ornate", "", 0, null, new Rectangle(310, 110, 40, 16), null);
        Widget pool1 = proxyGeWidget("-", "", 0, null, new Rectangle(310, 130, 40, 16), null);
        Widget enter0 = proxyGeWidget("Enter", "", 0, new String[]{"Enter"}, new Rectangle(410, 108, 45, 20), null);
        Widget enter1 = proxyGeWidget("Enter", "", 0, new String[]{"Enter"}, new Rectangle(410, 128, 45, 20), null);
        Widget visitLast = proxyGeWidget("Visit-Last", "", 0, new String[]{"Visit-Last"}, new Rectangle(350, 290, 90, 24), null);

        Map<String, Widget> pohBoardWidgets = new HashMap<>();
        pohBoardWidgets.put("52:0", proxyGeWidget("", "", 0, null, new Rectangle(10, 10, 490, 310), null));
        pohBoardWidgets.put("52:9", proxyGeWidget("", "", 0, null, new Rectangle(40, 100, 90, 180), new Widget[]{hostName0, hostName1}));
        pohBoardWidgets.put("52:13", proxyGeWidget("", "", 0, null, new Rectangle(180, 100, 20, 180), new Widget[]{altar0, altar1}));
        pohBoardWidgets.put("52:14", proxyGeWidget("", "", 0, null, new Rectangle(210, 100, 40, 180), new Widget[]{nexus0, nexus1}));
        pohBoardWidgets.put("52:15", proxyGeWidget("", "", 0, null, new Rectangle(260, 100, 40, 180), new Widget[]{glory0, glory1}));
        pohBoardWidgets.put("52:16", proxyGeWidget("", "", 0, null, new Rectangle(310, 100, 40, 180), new Widget[]{pool0, pool1}));
        pohBoardWidgets.put("52:19", proxyGeWidget("", "", 0, null, new Rectangle(410, 100, 45, 180), new Widget[]{enter0, enter1}));
        pohBoardWidgets.put("52:22", visitLast);

        Client boardClient = proxyModalClient(330, pohBoardWidgets, Collections.emptyMap(), Collections.emptyMap(), null);
        JsonObject pohBoard = SnapshotBuilder.buildPohOnly(boardClient);
        assertEquals("house_board", pohBoard.get("mode").getAsString());
        JsonObject hb = pohBoard.getAsJsonObject("house_board");
        assertTrue(hb.get("open").getAsBoolean());
        assertEquals(350, hb.getAsJsonArray("visit_last_box").get(0).getAsInt());
        JsonArray hosts = hb.getAsJsonArray("hosts");
        assertEquals(2, hosts.size());
        assertEquals("W330Host", hosts.get(0).getAsJsonObject().get("host_name").getAsString());
        assertTrue(hosts.get(0).getAsJsonObject().get("gilded_altar").getAsBoolean());
        assertTrue(hosts.get(0).getAsJsonObject().get("nexus").getAsBoolean());
        assertTrue(hosts.get(0).getAsJsonObject().get("jewellery_box").getAsBoolean());
        assertTrue(hosts.get(0).getAsJsonObject().get("pool").getAsBoolean());
        assertEquals(410, hosts.get(0).getAsJsonObject().getAsJsonArray("enter_box").get(0).getAsInt());
        assertFalse(hosts.get(1).getAsJsonObject().get("gilded_altar").getAsBoolean());

        // 2. PoH Portal Nexus (17)
        Map<String, Widget> nexusWidgets = new HashMap<>();
        Widget nxEntry1 = proxyGeWidget("1: Varrock", "", 0, new String[]{"Teleport"}, new Rectangle(50, 90, 160, 18), null);
        Widget nxEntry2 = proxyGeWidget("a: Kourend Castle", "", 0, new String[]{"Teleport"}, new Rectangle(50, 112, 160, 18), null);
        nexusWidgets.put("17:12", proxyGeWidget("", "", 0, null, new Rectangle(40, 80, 180, 180), new Widget[]{nxEntry1, nxEntry2}));
        JsonObject pohNexus = SnapshotBuilder.buildPohOnly(
            proxyModalClient(330, nexusWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertEquals("portal_nexus", pohNexus.get("mode").getAsString());
        JsonArray nxEntries = pohNexus.getAsJsonObject("portal_nexus").getAsJsonArray("entries");
        assertEquals(2, nxEntries.size());
        assertEquals("1", nxEntries.get(0).getAsJsonObject().get("key").getAsString());
        assertEquals("Varrock", nxEntries.get(0).getAsJsonObject().get("label").getAsString());
        assertEquals("a", nxEntries.get(1).getAsJsonObject().get("key").getAsString());
        assertEquals("Kourend Castle", nxEntries.get(1).getAsJsonObject().get("label").getAsString());

        // 3. PoH Jewellery Box (590)
        Map<String, Widget> jboxWidgets = new HashMap<>();
        Widget jbTitle = proxyGeWidget("Amulet of Glory", "", 0, null, new Rectangle(340, 60, 120, 18), null);
        Widget jbDest = proxyGeWidget("g: Edgeville", "", 0, new String[]{"Teleport"}, new Rectangle(340, 82, 120, 18), null);
        jboxWidgets.put("590:7", proxyGeWidget("", "", 0, null, new Rectangle(335, 55, 130, 140), new Widget[]{jbTitle, jbDest}));
        JsonObject pohJbox = SnapshotBuilder.buildPohOnly(
            proxyModalClient(330, jboxWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertEquals("jewellery_box", pohJbox.get("mode").getAsString());
        JsonArray jbEntries = pohJbox.getAsJsonObject("jewellery_box").getAsJsonArray("entries");
        assertEquals(1, jbEntries.size());
        assertEquals("g", jbEntries.get(0).getAsJsonObject().get("key").getAsString());
        assertEquals("Edgeville", jbEntries.get(0).getAsJsonObject().get("label").getAsString());
        assertEquals("Amulet of Glory", jbEntries.get(0).getAsJsonObject().get("category").getAsString());

        // 4. Bank tabs + withdraw_x_value (3960) + active_bank_tab (4150) + scroll metrics
        Map<String, Widget> bankWidgets = new HashMap<>();
        Widget tab0 = proxyGeWidget("", "View all items", 0, new String[]{"View all items"}, new Rectangle(50, 42, 36, 32), null);
        Widget tab1 = proxyGeWidget("", "Tab 1", 0, new String[]{"View tab 1"}, new Rectangle(90, 42, 36, 32), null);
        bankWidgets.put("12:11", proxyGeWidget("", "", 0, null, new Rectangle(48, 40, 400, 36), new Widget[]{tab0, tab1}));
        Widget bankScrollContainer = (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "isHidden": return false;
                    case "getBounds": return new Rectangle(50, 80, 400, 210);
                    case "getScrollY": return 64;
                    case "getScrollHeight": return 820;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
        Map<Integer, Widget> bankComps = new HashMap<>();
        bankComps.put(ComponentID.BANK_ITEM_CONTAINER, bankScrollContainer);
        Map<Integer, Integer> bankVarbits = new HashMap<>();
        bankVarbits.put(3960, 14);
        bankVarbits.put(4150, 1);
        bankVarbits.put(5542, 1);
        Widget selectedHerb = (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getItemId": return 257;
                    case "getIndex": return 4;
                    case "getName": return "<col=ff9040>Ranarr weed</col>";
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
        Client bankInvClient = proxyModalClient(330, bankWidgets, bankComps, bankVarbits, selectedHerb);
        JsonObject bankRes = SnapshotBuilder.buildBankOnly(bankInvClient, null);
        assertTrue(bankRes.get("open").getAsBoolean());
        assertEquals(14, bankRes.get("withdraw_x_value").getAsInt());
        assertEquals(1, bankRes.get("active_bank_tab").getAsInt());
        assertEquals(2, bankRes.getAsJsonArray("tabs").size());
        assertEquals("View all items", bankRes.getAsJsonArray("tabs").get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(80, bankRes.getAsJsonArray("scroll_bounds").get(1).getAsInt());
        assertEquals(64, bankRes.get("scroll_y").getAsInt());
        assertEquals(820, bankRes.get("scroll_height").getAsInt());

        // 5. Inventory shift_drop_enabled (5542) + selected_widget in /v1/inventory and buildSnapshot()
        JsonObject invRes = SnapshotBuilder.buildInventoryOnly(bankInvClient);
        assertTrue(invRes.get("shift_drop_enabled").getAsBoolean());
        JsonObject selObj = invRes.getAsJsonObject("selected_widget");
        assertTrue(selObj.get("selected").getAsBoolean());
        assertEquals(257, selObj.get("item_id").getAsInt());
        assertEquals(4, selObj.get("slot").getAsInt());
        assertEquals("Ranarr weed", selObj.get("name").getAsString());

        // 6. /v1/ui-modals: in_cutscene (542), quest_scroll (153), welcome_screen (378), world_switcher (69) + scroll clip + ?world=N
        Map<String, Widget> modalWidgets = new HashMap<>();
        modalWidgets.put("153:4", proxyGeWidget("You have completed Cook's Assistant!", "", 0, null, new Rectangle(120, 80, 260, 24), null));
        modalWidgets.put("153:16", proxyGeWidget("", "Close", 0, new String[]{"Close"}, new Rectangle(460, 28, 24, 24), null));
        modalWidgets.put("378:78", proxyGeWidget("CLICK HERE TO PLAY", "", 0, new String[]{"Play"}, new Rectangle(280, 310, 200, 70), null));

        // World switcher: 69:17 scroll area, 69:18 stride-6 rows (W330 visible, W302 scrolled off)
        Widget wsScroll = proxyGeWidget("", "", 0, null, new Rectangle(550, 210, 180, 180), null);
        Widget w330Btn = proxyGeWidget("", "", 0, new String[]{"Switch"}, new Rectangle(555, 220, 170, 16), null);
        Widget w330Star = proxyGeWidget("", "Members", 0, null, new Rectangle(556, 220, 12, 16), null);
        Widget w330Num = proxyGeWidget("330", "", 0, null, new Rectangle(570, 220, 28, 16), null);
        Widget w330Flag = proxyGeWidget("", "", 0, null, new Rectangle(600, 220, 16, 16), null);
        Widget w330Players = proxyGeWidget("1,842", "", 0, null, new Rectangle(620, 220, 36, 16), null);
        Widget w330Act = proxyGeWidget("House Party - Rimmington", "", 0, null, new Rectangle(660, 220, 65, 16), null);

        Widget w302Btn = proxyGeWidget("", "", 0, new String[]{"Switch"}, new Rectangle(555, 430, 170, 16), null);
        Widget w302Star = proxyGeWidget("", "Members", 0, null, new Rectangle(556, 430, 12, 16), null);
        Widget w302Num = proxyGeWidget("302", "", 0, null, new Rectangle(570, 430, 28, 16), null);
        Widget w302Flag = proxyGeWidget("", "", 0, null, new Rectangle(600, 430, 16, 16), null);
        Widget w302Players = proxyGeWidget("1,200", "", 0, null, new Rectangle(620, 430, 36, 16), null);
        Widget w302Act = proxyGeWidget("Trade - Members", "", 0, null, new Rectangle(660, 430, 65, 16), null);

        modalWidgets.put("69:17", wsScroll);
        modalWidgets.put("69:18", proxyGeWidget("", "", 0, null, new Rectangle(550, 210, 180, 260),
            new Widget[]{w330Btn, w330Star, w330Num, w330Flag, w330Players, w330Act,
                w302Btn, w302Star, w302Num, w302Flag, w302Players, w302Act}));
        // Also mount PoH board to verify compact ui_modals.poh_mode in buildSnapshot()
        modalWidgets.put("52:0", proxyGeWidget("", "", 0, null, new Rectangle(10, 10, 490, 310), null));

        Map<Integer, Integer> modalVarbits = new HashMap<>();
        modalVarbits.put(542, 1);
        modalVarbits.put(5542, 1);

        World[] modalWorlds = new World[]{
            proxyWorld(330, EnumSet.of(WorldType.MEMBERS), 1842, "House Party - Rimmington"),
            proxyWorld(302, EnumSet.of(WorldType.MEMBERS), 1200, "Trade - Members")
        };
        Client modalClient = proxyModalClient(301, modalWidgets, Collections.emptyMap(), modalVarbits, selectedHerb, modalWorlds);
        JsonObject modals = SnapshotBuilder.buildUiModalsOnly(modalClient, null);
        assertTrue(modals.get("in_cutscene").getAsBoolean());
        JsonObject qs = modals.getAsJsonObject("quest_scroll");
        assertTrue(qs.get("open").getAsBoolean());
        assertEquals("You have completed Cook's Assistant!", qs.get("title").getAsString());
        assertEquals(460, qs.getAsJsonArray("close_box").get(0).getAsInt());
        JsonObject wel = modals.getAsJsonObject("welcome_screen");
        assertTrue(wel.get("open").getAsBoolean());
        assertEquals(280, wel.getAsJsonArray("play_box").get(0).getAsInt());
        JsonObject ws = modals.getAsJsonObject("world_switcher");
        assertTrue(ws.get("open").getAsBoolean());
        assertEquals(301, ws.get("current_world").getAsInt());
        JsonArray worldRows = ws.getAsJsonArray("worlds");
        assertEquals(1, worldRows.size(), "Scrolled-off world 302 must be clipped out against 69:17");
        assertEquals(330, worldRows.get(0).getAsJsonObject().get("world").getAsInt());
        assertTrue(worldRows.get(0).getAsJsonObject().get("members").getAsBoolean());
        assertEquals(1842, worldRows.get(0).getAsJsonObject().get("players").getAsInt());
        assertEquals("House Party - Rimmington", worldRows.get(0).getAsJsonObject().get("activity").getAsString());
        assertEquals("world_list", worldRows.get(0).getAsJsonObject().get("metadata_source").getAsString());

        // Filter ?world=301 excludes 330
        JsonObject filteredModals = SnapshotBuilder.buildUiModalsOnly(modalClient, 301);
        assertEquals(0, filteredModals.getAsJsonObject("world_switcher").getAsJsonArray("worlds").size());

        // Compact ui_modals + shift_drop_enabled + selected_widget in buildSnapshot()
        JsonObject snap = SnapshotBuilder.buildSnapshot(modalClient, SnapshotBuilder.RuntimeState.EMPTY);
        assertTrue(snap.get("shift_drop_enabled").getAsBoolean());
        assertTrue(snap.getAsJsonObject("selected_widget").get("selected").getAsBoolean());
        JsonObject compact = snap.getAsJsonObject("ui_modals");
        assertTrue(compact.get("in_cutscene").getAsBoolean());
        assertTrue(compact.get("quest_scroll_open").getAsBoolean());
        assertTrue(compact.get("welcome_open").getAsBoolean());
        assertTrue(compact.get("world_switcher_open").getAsBoolean());
        assertEquals("house_board", compact.get("poh_mode").getAsString());
    }

    @Test
    void travelUiEndpointCoversFairyRingDialsLogSpiritTreeGliderAndCharter()
    {
        // 1. Logged-out defaults
        JsonObject loggedOut = SnapshotBuilder.buildTravelUiOnly(null);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, loggedOut.get("schema").getAsString());
        assertFalse(loggedOut.get("logged_in").getAsBoolean());
        assertEquals("none", loggedOut.get("active_ui").getAsString());
        assertFalse(loggedOut.getAsJsonObject("fairy_ring").get("open").getAsBoolean());
        assertFalse(loggedOut.getAsJsonObject("spirit_tree").get("open").getAsBoolean());
        assertFalse(loggedOut.getAsJsonObject("glider").get("open").getAsBoolean());
        assertFalse(loggedOut.getAsJsonObject("charter").get("open").getAsBoolean());

        // 2. Exact OSRS Fairy Ring varbit->letter decoding (3985, 3986, 3987)
        assertEquals("A", SnapshotBuilder.decodeFairyRingLeft(0));
        assertEquals("D", SnapshotBuilder.decodeFairyRingLeft(1));
        assertEquals("C", SnapshotBuilder.decodeFairyRingLeft(2));
        assertEquals("B", SnapshotBuilder.decodeFairyRingLeft(3));
        assertEquals("I", SnapshotBuilder.decodeFairyRingMiddle(0));
        assertEquals("L", SnapshotBuilder.decodeFairyRingMiddle(1));
        assertEquals("K", SnapshotBuilder.decodeFairyRingMiddle(2));
        assertEquals("J", SnapshotBuilder.decodeFairyRingMiddle(3));
        assertEquals("P", SnapshotBuilder.decodeFairyRingRight(0));
        assertEquals("S", SnapshotBuilder.decodeFairyRingRight(1));
        assertEquals("R", SnapshotBuilder.decodeFairyRingRight(2));
        assertEquals("Q", SnapshotBuilder.decodeFairyRingRight(3));
        assertEquals("DKR", SnapshotBuilder.extractFairyRingCode("D K R - Edgeville"));
        assertEquals("AIR", SnapshotBuilder.extractFairyRingCode("Use code AIR"));

        // 3. Fairy Ring (398) + Travel Log (381) active -> DKR (raw 1, 2, 2)
        Map<String, Widget> frWidgets = new HashMap<>();
        frWidgets.put("398:19", proxyGeWidget("", "", 0, new String[]{"Rotate clockwise"}, new Rectangle(70, 210, 40, 30), null));
        frWidgets.put("398:20", proxyGeWidget("", "", 0, new String[]{"Rotate counter-clockwise"}, new Rectangle(115, 210, 40, 30), null));
        frWidgets.put("398:21", proxyGeWidget("", "", 0, new String[]{"Rotate clockwise"}, new Rectangle(190, 210, 40, 30), null));
        frWidgets.put("398:22", proxyGeWidget("", "", 0, new String[]{"Rotate counter-clockwise"}, new Rectangle(235, 210, 40, 30), null));
        frWidgets.put("398:23", proxyGeWidget("", "", 0, new String[]{"Rotate clockwise"}, new Rectangle(310, 210, 40, 30), null));
        frWidgets.put("398:24", proxyGeWidget("", "", 0, new String[]{"Rotate counter-clockwise"}, new Rectangle(355, 210, 40, 30), null));
        frWidgets.put("398:26", proxyGeWidget("Teleport to this location", "", 0, new String[]{"Confirm"}, new Rectangle(180, 275, 160, 32), null));
        frWidgets.put("381:0", proxyGeWidget("", "", 0, null, new Rectangle(550, 200, 190, 260), null));
        frWidgets.put("381:141", proxyGeWidget("Edgeville", "DKR", 0, new String[]{"Use code DKR"}, new Rectangle(560, 225, 150, 18), null));
        frWidgets.put("381:151", proxyGeWidget("D K R", "", 0, null, new Rectangle(560, 225, 45, 18), null));
        Widget logAir = proxyGeWidget("A I R - South of Ardougne", "", 0, new String[]{"Use code AIR"}, new Rectangle(560, 300, 150, 18), null);
        frWidgets.put("381:8", proxyGeWidget("", "", 0, null, new Rectangle(555, 280, 175, 160), new Widget[]{logAir}));

        Map<Integer, Integer> frVarbits = new HashMap<>();
        frVarbits.put(3985, 1); // D
        frVarbits.put(3986, 2); // K
        frVarbits.put(3987, 2); // R

        JsonObject frResp = SnapshotBuilder.buildTravelUiOnly(
            proxyModalClient(330, frWidgets, Collections.emptyMap(), frVarbits, null));
        assertEquals("fairy_ring", frResp.get("active_ui").getAsString());
        JsonObject fr = frResp.getAsJsonObject("fairy_ring");
        assertTrue(fr.get("open").getAsBoolean());
        assertEquals("DKR", fr.get("current_code").getAsString());
        assertEquals("D", fr.getAsJsonObject("dials").getAsJsonObject("left").get("letter").getAsString());
        assertEquals(70, fr.getAsJsonObject("dials").getAsJsonObject("left").getAsJsonArray("cw_box").get(0).getAsInt());
        assertEquals(115, fr.getAsJsonObject("dials").getAsJsonObject("left").getAsJsonArray("ccw_box").get(0).getAsInt());
        assertEquals("K", fr.getAsJsonObject("dials").getAsJsonObject("middle").get("letter").getAsString());
        assertEquals("R", fr.getAsJsonObject("dials").getAsJsonObject("right").get("letter").getAsString());
        assertEquals(180, fr.getAsJsonArray("confirm_box").get(0).getAsInt());
        assertTrue(fr.get("travel_log_open").getAsBoolean());
        JsonArray logEntries = fr.getAsJsonArray("travel_log_entries");
        assertEquals(2, logEntries.size());
        assertEquals("DKR", logEntries.get(0).getAsJsonObject().get("code").getAsString());
        assertTrue(logEntries.get(0).getAsJsonObject().get("favorite").getAsBoolean());
        assertEquals("Edgeville", logEntries.get(0).getAsJsonObject().get("label").getAsString());
        assertEquals("AIR", logEntries.get(1).getAsJsonObject().get("code").getAsString());
        assertFalse(logEntries.get(1).getAsJsonObject().get("favorite").getAsBoolean());

        // 4. Spirit Tree / Adventure Log (187)
        Map<String, Widget> stWidgets = new HashMap<>();
        Widget stTitle = proxyGeWidget("Spirit Tree Locations", "", 0, null, new Rectangle(120, 40, 260, 20), null);
        stWidgets.put("187:0", proxyGeWidget("", "", 0, null, new Rectangle(100, 30, 300, 30), new Widget[]{stTitle}));
        Widget stOpt1 = proxyGeWidget("<col=735a28>1</col>: Tree Gnome Village", "", 0, new String[]{"Continue"}, new Rectangle(110, 75, 250, 18), null);
        Widget stOpt2 = proxyGeWidget("<col=5f5f5f><str>2: Brimhaven</str></col>", "", 0, null, new Rectangle(110, 95, 250, 18), null);
        stWidgets.put("187:3", proxyGeWidget("", "", 0, null, new Rectangle(105, 70, 280, 180), new Widget[]{stOpt1, stOpt2}));

        JsonObject stResp = SnapshotBuilder.buildTravelUiOnly(
            proxyModalClient(330, stWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertEquals("spirit_tree", stResp.get("active_ui").getAsString());
        JsonObject st = stResp.getAsJsonObject("spirit_tree");
        assertTrue(st.get("open").getAsBoolean());
        assertEquals("Spirit Tree Locations", st.get("title").getAsString());
        JsonArray stOpts = st.getAsJsonArray("options");
        assertEquals(2, stOpts.size());
        assertEquals("1", stOpts.get(0).getAsJsonObject().get("hotkey").getAsString());
        assertEquals("Tree Gnome Village", stOpts.get(0).getAsJsonObject().get("label").getAsString());
        assertTrue(stOpts.get(0).getAsJsonObject().get("enabled").getAsBoolean());
        assertFalse(stOpts.get(1).getAsJsonObject().get("enabled").getAsBoolean());

        // 5. Gnome Glider (138)
        Map<String, Widget> glWidgets = new HashMap<>();
        glWidgets.put("138:0", proxyGeWidget("", "", 0, null, new Rectangle(10, 10, 490, 310), null));
        glWidgets.put("138:4", proxyGeWidget("", "", 0, new String[]{"Ta Quir Priw"}, new Rectangle(80, 70, 36, 36), null));
        glWidgets.put("138:13", proxyGeWidget("", "", 0, new String[]{"Kar-Hewo"}, new Rectangle(350, 210, 36, 36), null));
        glWidgets.put("138:16", proxyGeWidget("", "", 0, new String[]{"Gandius"}, new Rectangle(280, 260, 36, 36), null));

        JsonObject glResp = SnapshotBuilder.buildTravelUiOnly(
            proxyModalClient(330, glWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertEquals("glider", glResp.get("active_ui").getAsString());
        JsonArray glDests = glResp.getAsJsonObject("glider").getAsJsonArray("destinations");
        assertEquals(3, glDests.size());
        assertEquals("Ta Quir Priw", glDests.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals("Grand Tree", glDests.get(0).getAsJsonObject().get("location").getAsString());
        assertEquals("Gnome", glDests.get(0).getAsJsonObject().get("code").getAsString());
        assertEquals("Kar-Hewo", glDests.get(1).getAsJsonObject().get("name").getAsString());
        assertEquals("Al Kharid", glDests.get(1).getAsJsonObject().get("location").getAsString());

        // 6. Charter Ship (72)
        Map<String, Widget> chWidgets = new HashMap<>();
        Widget chBrim = proxyGeWidget("Brimhaven (1,600 coins)", "", 0, new String[]{"Charter"}, new Rectangle(190, 180, 80, 22), null);
        Widget chPrif = proxyGeWidget("<col=5f5f5f>Prifddinas (3,200 coins)</col>", "", 0, null, new Rectangle(90, 140, 80, 22), null);
        chWidgets.put("72:3", proxyGeWidget("", "", 0, null, new Rectangle(20, 20, 470, 290), new Widget[]{chBrim, chPrif}));

        JsonObject chResp = SnapshotBuilder.buildTravelUiOnly(
            proxyModalClient(330, chWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertEquals("charter", chResp.get("active_ui").getAsString());
        JsonArray chDests = chResp.getAsJsonObject("charter").getAsJsonArray("destinations");
        assertEquals(2, chDests.size());
        assertEquals("Brimhaven", chDests.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(1600, chDests.get(0).getAsJsonObject().get("fare_gp").getAsInt());
        assertTrue(chDests.get(0).getAsJsonObject().get("enabled").getAsBoolean());
        assertEquals("Prifddinas", chDests.get(1).getAsJsonObject().get("name").getAsString());
        assertEquals(3200, chDests.get(1).getAsJsonObject().get("fare_gp").getAsInt());
        assertFalse(chDests.get(1).getAsJsonObject().get("enabled").getAsBoolean());
    }

    @Test
    void v039FarmingShopClueAnvilMouldSlayerMinigameAndWallObjectOpenClosed()
    {
        // 1. Farming patches (4771..4775) + Birdhouses (1626..1629)
        Map<Integer, Integer> farmVarbits = new HashMap<>();
        farmVarbits.put(4771, 0);   // empty
        farmVarbits.put(4772, 34);  // ranarr growing stage 2
        farmVarbits.put(4773, 36);  // ranarr ready stage 4
        farmVarbits.put(4774, 130); // diseased
        farmVarbits.put(4775, 171); // dead

        Map<Integer, Integer> farmVarps = new HashMap<>();
        farmVarps.put(1626, 0);  // verdant_south empty
        farmVarps.put(1627, 22); // verdant_north magic built
        farmVarps.put(1628, 23); // mushroom_meadow magic seeded
        farmVarps.put(1629, 27); // tar_swamp redwood ready
        farmVarps.put(394, 142); // SLAYER_TASK_SIZE (remaining)
        farmVarps.put(395, 58);  // SLAYER_TASK_CREATURE (task_id)
        farmVarbits.put(4067, 6); // Duradel/Kuradal

        Player localPlayer = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> "getWorldLocation".equals(m.getName()) ? new WorldPoint(3763, 3870, 1) : defaultValue(m.getReturnType())
        );

        Client farmClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 2000;
                    case "getWorld": return 330;
                    case "getLocalPlayer": return localPlayer;
                    case "getVarbitValue": return farmVarbits.getOrDefault((Integer) a[0], 0);
                    case "getVarpValue": return farmVarps.getOrDefault((Integer) a[0], 0);
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject farm = SnapshotBuilder.buildFarmingStateOnly(farmClient);
        assertTrue(farm.get("region_id").getAsInt() > 0);
        JsonArray patches = farm.getAsJsonArray("patches");
        assertEquals(5, patches.size());
        assertEquals("empty", patches.get(0).getAsJsonObject().get("state").getAsString());
        assertEquals("growing", patches.get(1).getAsJsonObject().get("state").getAsString());
        assertEquals("ranarr", patches.get(1).getAsJsonObject().get("crop").getAsString());
        assertEquals("ready", patches.get(2).getAsJsonObject().get("state").getAsString());
        assertEquals("diseased", patches.get(3).getAsJsonObject().get("state").getAsString());
        assertEquals("dead", patches.get(4).getAsJsonObject().get("state").getAsString());

        JsonArray bhs = farm.getAsJsonArray("birdhouses");
        assertEquals(4, bhs.size());
        assertEquals("verdant_south", bhs.get(0).getAsJsonObject().get("location").getAsString());
        assertEquals("empty", bhs.get(0).getAsJsonObject().get("state").getAsString());
        assertEquals("built", bhs.get(1).getAsJsonObject().get("state").getAsString());
        assertEquals("magic", bhs.get(1).getAsJsonObject().get("tier").getAsString());
        assertEquals("seeded", bhs.get(2).getAsJsonObject().get("state").getAsString());
        assertEquals("ready", bhs.get(3).getAsJsonObject().get("state").getAsString());
        assertEquals("redwood", bhs.get(3).getAsJsonObject().get("tier").getAsString());

        // 2. Slayer block in /v1/player
        JsonObject playerRes = SnapshotBuilder.buildPlayerOnly(farmClient);
        JsonObject slayer = playerRes.getAsJsonObject("player").getAsJsonObject("slayer");
        assertEquals(58, slayer.get("task_id").getAsInt());
        assertEquals(142, slayer.get("remaining").getAsInt());
        assertEquals(6, slayer.get("master_id").getAsInt());
        assertEquals("Duradel/Kuradal", slayer.get("master_name").getAsString());

        // 3. Smithing Anvil (Group 312) & Jewellery Mould (Group 446) in /v1/makex
        Map<String, Widget> anvilWidgets = new HashMap<>();
        anvilWidgets.put("312:0", proxyGeWidget("", "", 0, null, new Rectangle(20, 20, 480, 290), null));
        Widget plateName = proxyGeWidget("Mithril platebody", "", 0, null, new Rectangle(60, 120, 90, 16), null);
        Widget plateBars = proxyGeWidget("5 bars", "", 0, null, new Rectangle(60, 138, 60, 14), null);
        Widget plateIcon = proxyGeWidget("", "", 1121, null, new Rectangle(30, 120, 32, 32), null);
        anvilWidgets.put("312:22", proxyGeWidget("", "", 0, new String[]{"Smith"}, new Rectangle(30, 118, 120, 40),
            new Widget[]{plateIcon, plateName, plateBars}));

        ItemContainer barInv = proxyContainer(new Item[]{new Item(2359, 10)});
        Client anvilClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 2001;
                    case "getItemContainer": return a[0] == InventoryID.INVENTORY ? barInv : null;
                    case "getWidget":
                        if (a.length == 2) return anvilWidgets.get(a[0] + ":" + a[1]);
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
        JsonObject anvilRes = SnapshotBuilder.buildMakexOnly(anvilClient);
        assertTrue(anvilRes.get("open").getAsBoolean());
        assertEquals("anvil", anvilRes.get("interface").getAsString());
        assertEquals(10, anvilRes.get("bar_count").getAsInt());
        assertEquals(1, anvilRes.getAsJsonArray("items").size());
        assertEquals("Mithril platebody", anvilRes.getAsJsonArray("items").get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(5, anvilRes.getAsJsonArray("items").get(0).getAsJsonObject().get("bars_required").getAsInt());
        assertTrue(anvilRes.getAsJsonArray("items").get(0).getAsJsonObject().get("eligible").getAsBoolean());

        Map<String, Widget> mouldWidgets = new HashMap<>();
        mouldWidgets.put("446:0", proxyGeWidget("", "", 0, null, new Rectangle(20, 20, 480, 290), null));
        mouldWidgets.put("446:8", proxyGeWidget("", "Gold ring", 1635, new String[]{"Make"}, new Rectangle(50, 90, 36, 36), null));
        JsonObject mouldRes = SnapshotBuilder.buildMakexOnly(
            proxyModalClient(330, mouldWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertTrue(mouldRes.get("open").getAsBoolean());
        assertEquals("jewellery_mould", mouldRes.get("interface").getAsString());
        assertEquals("Gold ring", mouldRes.getAsJsonArray("items").get(0).getAsJsonObject().get("name").getAsString());

        // 4. Shop (Group 300)
        Map<String, Widget> shopWidgets = new HashMap<>();
        shopWidgets.put("300:1", proxyGeWidget("Aubury's Rune Shop", "", 0, null, new Rectangle(20, 20, 460, 24), null));
        Widget shopItem0 = proxyBankItemWidget(556, 5000, "Air rune", new Rectangle(45, 70, 36, 36));
        shopWidgets.put("300:16", proxyGeWidget("", "", 0, null, new Rectangle(40, 65, 420, 210), new Widget[]{shopItem0}));
        shopWidgets.put("300:15", proxyGeWidget("<col=ffffff>50</col>", "", 0, null, new Rectangle(350, 280, 30, 18), null));
        JsonObject shopRes = SnapshotBuilder.buildShopOnly(
            proxyModalClient(330, shopWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertTrue(shopRes.get("open").getAsBoolean());
        assertEquals("Aubury's Rune Shop", shopRes.get("title").getAsString());
        assertEquals("50", shopRes.get("buy_mode").getAsString());
        assertEquals(1, shopRes.getAsJsonArray("items").size());
        assertEquals(556, shopRes.getAsJsonArray("items").get(0).getAsJsonObject().get("item_id").getAsInt());

        // 5. Minigame Tab (Group 76) in /v1/travel-ui
        Map<String, Widget> mgWidgets = new HashMap<>();
        mgWidgets.put("76:0", proxyGeWidget("", "", 0, null, new Rectangle(550, 210, 185, 250), null));
        mgWidgets.put("76:6", proxyGeWidget("Nightmare Zone", "", 0, new String[]{"Select"}, new Rectangle(560, 230, 160, 20), null));
        mgWidgets.put("76:11", proxyGeWidget("Nightmare Zone", "", 0, null, new Rectangle(560, 230, 140, 20), null));
        mgWidgets.put("76:32", proxyGeWidget("Teleport", "", 0, new String[]{"Teleport"}, new Rectangle(580, 420, 120, 24), null));
        Widget mgAct0 = proxyGeWidget("Pest Control", "", 0, null, new Rectangle(562, 260, 150, 16), null);
        mgWidgets.put("76:22", proxyGeWidget("", "", 0, null, new Rectangle(560, 255, 160, 120), new Widget[]{mgAct0}));
        JsonObject mgResp = SnapshotBuilder.buildTravelUiOnly(
            proxyModalClient(330, mgWidgets, Collections.emptyMap(), Collections.emptyMap(), null));
        assertEquals("minigame_tab", mgResp.get("active_ui").getAsString());
        JsonObject mg = mgResp.getAsJsonObject("minigame_tab");
        assertTrue(mg.get("open").getAsBoolean());
        assertEquals("Nightmare Zone", mg.get("selected_activity").getAsString());
        assertEquals(580, mg.getAsJsonArray("teleport_box").get(0).getAsInt());
        assertEquals(1, mg.getAsJsonArray("activities").size());

        // 6. Clue (Text 203, Puzzle Box 306, Map 205)
        Map<String, Widget> clueTextW = new HashMap<>();
        clueTextW.put("203:2", proxyGeWidget("04 degrees 13 minutes north<br>12 degrees 45 minutes east", "", 0, null, new Rectangle(80, 80, 320, 160), null));
        JsonObject clueTextRes = SnapshotBuilder.buildClueOnly(
            proxyModalClient(330, clueTextW, Collections.emptyMap(), Collections.emptyMap(), null));
        assertTrue(clueTextRes.get("open").getAsBoolean());
        assertEquals("text", clueTextRes.get("kind").getAsString());
        assertEquals(2, clueTextRes.getAsJsonArray("text_lines").size());

        Widget[] puzCells = new Widget[25];
        for (int i = 0; i < 25; i++)
        {
            puzCells[i] = proxyBankItemWidget(i == 24 ? -1 : (2749 + i), 1, "", new Rectangle(100 + (i % 5) * 40, 80 + (i / 5) * 40, 36, 36));
        }
        Map<String, Widget> puzW = new HashMap<>();
        puzW.put("306:4", proxyGeWidget("", "", 0, null, new Rectangle(95, 75, 220, 220), puzCells));
        JsonObject puzRes = SnapshotBuilder.buildClueOnly(
            proxyModalClient(330, puzW, Collections.emptyMap(), Collections.emptyMap(), null));
        assertTrue(puzRes.get("open").getAsBoolean());
        assertEquals("puzzle_box", puzRes.get("kind").getAsString());
        JsonObject puz = puzRes.getAsJsonObject("puzzle");
        assertEquals(25, puz.getAsJsonArray("tiles").size());
        assertEquals(24, puz.get("empty_index").getAsInt());
        assertEquals(-1, puz.getAsJsonArray("tiles").get(24).getAsInt());
        assertEquals(25, puz.getAsJsonArray("tile_boxes").size());

        Map<String, Widget> mapW = new HashMap<>();
        mapW.put("205:0", proxyGeWidget("", "", 0, null, new Rectangle(40, 40, 420, 260), null));
        JsonObject mapRes = SnapshotBuilder.buildClueOnly(
            proxyModalClient(330, mapW, Collections.emptyMap(), Collections.emptyMap(), null));
        assertTrue(mapRes.get("open").getAsBoolean());
        assertEquals("map", mapRes.get("kind").getAsString());
        assertEquals(205, mapRes.get("map_widget_id").getAsInt());
    }

    @Test
    void bankControlsDefaultQuantity10NeverHijacksQty1Box()
    {
        // Regression for Sprint A #2 (SnapshotBuilder.java:601):
        // Visiting "Default quantity: 10" BEFORE "Default quantity: 1" (or with no qty-1 widget at all)
        // must NEVER assign qty_1_box to the 10-quantity widget.
        Widget itemContainer = proxyGeWidget("", "", 0, null, new Rectangle(50, 80, 400, 200), null);
        Widget qty10Only = proxyGeWidget("", "", 0, new String[]{"Default quantity: 10"}, new Rectangle(310, 300, 26, 22), null);
        Widget qty1Later = proxyGeWidget("", "", 0, new String[]{"Default quantity: 1"}, new Rectangle(250, 300, 26, 22), null);

        // Case A: 10-only fixture -> qty_1_box MUST be null, qty_10_box = [310, 300, 26, 22]
        Map<String, Widget> tenOnly = new HashMap<>();
        tenOnly.put("12:13", itemContainer);
        tenOnly.put("12:20", qty10Only);
        JsonObject resTenOnly = SnapshotBuilder.buildBankOnly(
            proxyModalClient(330, tenOnly, Collections.emptyMap(), Collections.emptyMap(), null), null);
        JsonObject ctrlsTenOnly = resTenOnly.getAsJsonObject("controls");
        assertTrue(ctrlsTenOnly.get("qty_1_box").isJsonNull(), "10-only fixture must leave qty_1_box null");
        assertEquals(310, ctrlsTenOnly.getAsJsonArray("qty_10_box").get(0).getAsInt());

        // Case B: 10 visited before 1 -> qty_1_box = [250,...], qty_10_box = [310,...]
        Map<String, Widget> tenBeforeOne = new HashMap<>();
        tenBeforeOne.put("12:13", itemContainer);
        tenBeforeOne.put("12:20", qty10Only);
        tenBeforeOne.put("12:25", qty1Later);
        JsonObject resPermuted = SnapshotBuilder.buildBankOnly(
            proxyModalClient(330, tenBeforeOne, Collections.emptyMap(), Collections.emptyMap(), null), null);
        JsonObject ctrlsPermuted = resPermuted.getAsJsonObject("controls");
        assertEquals(250, ctrlsPermuted.getAsJsonArray("qty_1_box").get(0).getAsInt());
        assertEquals(310, ctrlsPermuted.getAsJsonArray("qty_10_box").get(0).getAsInt());
    }

    private static World proxyWorld(int id, EnumSet<WorldType> types, int playerCount, String activity)
    {
        return (World) Proxy.newProxyInstance(
            World.class.getClassLoader(),
            new Class<?>[]{World.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return id;
                    case "getTypes": return types;
                    case "getPlayerCount": return playerCount;
                    case "getActivity": return activity;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Client proxyModalClient(
        int world,
        Map<String, Widget> byGroup,
        Map<Integer, Widget> byComp,
        Map<Integer, Integer> varbits,
        Widget selectedWidget)
    {
        return proxyModalClient(world, byGroup, byComp, varbits, selectedWidget, null);
    }

    private static Client proxyModalClient(
        int world,
        Map<String, Widget> byGroup,
        Map<Integer, Widget> byComp,
        Map<Integer, Integer> varbits,
        Widget selectedWidget,
        World[] worldList)
    {
        return (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 1600;
                    case "getWorld": return world;
                    case "getWorldList": return worldList;
                    case "getVarbitValue": return varbits.getOrDefault((Integer) a[0], 0);
                    case "isWidgetSelected": return selectedWidget != null;
                    case "getSelectedWidget": return selectedWidget;
                    case "getWidget":
                        if (a.length == 1 && a[0] instanceof Integer) return byComp.get(a[0]);
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer) return byGroup.get(a[0] + ":" + a[1]);
                        return null;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Widget proxyBankItemWidget(int itemId, int qty, String name, Rectangle bounds)
    {
        return (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getItemId": return itemId;
                    case "getItemQuantity": return qty;
                    case "getName": return name;
                    case "getBounds": return bounds;
                    case "isHidden": return false;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Client proxyGeClient(
        GrandExchangeOffer[] offers,
        ItemContainer inv,
        Map<String, Widget> byGroupChild,
        Map<Integer, Widget> byComponentId,
        int inputType,
        String inputText)
    {
        return (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 888;
                    case "getGrandExchangeOffers": return offers;
                    case "getItemContainer":
                        return a[0] == InventoryID.INVENTORY ? inv : null;
                    case "getItemDefinition":
                        int iid = (Integer) a[0];
                        if (iid == 561) return proxyItemComp("Nature rune", true, -1, null);
                        if (iid == 995) return proxyItemComp("Coins", true, -1, null);
                        return proxyItemComp("Item " + iid, false, -1, null);
                    case "getWidget":
                        if (a.length == 1 && a[0] instanceof Integer)
                        {
                            return byComponentId.get(a[0]);
                        }
                        if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer)
                        {
                            return byGroupChild.get(a[0] + ":" + a[1]);
                        }
                        return null;
                    case "getVarcIntValue":
                        return ((Integer) a[0]) == VarClientInt.INPUT_TYPE ? inputType : 0;
                    case "getVarcStrValue":
                        return ((Integer) a[0]) == VarClientStr.INPUT_TEXT ? inputText : "";
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Widget proxyGeWidget(
        String text,
        String name,
        int itemId,
        String[] actions,
        Rectangle bounds,
        Widget[] dynamicChildren)
    {
        return (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getText": return text;
                    case "getName": return name;
                    case "getItemId": return itemId;
                    case "getActions": return actions;
                    case "getBounds": return bounds;
                    case "isHidden": return false;
                    case "getDynamicChildren": return dynamicChildren;
                    case "getChildren": return dynamicChildren;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static ItemComposition proxyItemComp(String name, boolean stackable, int note, String[] actions)
    {
        return (ItemComposition) Proxy.newProxyInstance(
            ItemComposition.class.getClassLoader(),
            new Class<?>[]{ItemComposition.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getName": return name;
                    case "isStackable": return stackable;
                    case "getNote": return note;
                    case "getInventoryActions": return actions;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Widget proxyWidgetWithDynamicChildren(Widget[] dynamicChildren)
    {
        return (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                if ("isHidden".equals(m.getName())) return false;
                if ("getDynamicChildren".equals(m.getName())) return dynamicChildren;
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static Client proxyDialogueClient(Map<Integer, Widget> byComponentId, Map<String, Widget> byGroupChild)
    {
        return (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                if ("getWidget".equals(m.getName()))
                {
                    if (a.length == 1 && a[0] instanceof Integer)
                    {
                        return byComponentId.get(a[0]);
                    }
                    if (a.length == 2 && a[0] instanceof Integer && a[1] instanceof Integer)
                    {
                        return byGroupChild.get(a[0] + ":" + a[1]);
                    }
                }
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static Widget proxyWidgetWithBounds(String text, boolean hidden, Rectangle bounds, Widget[] children)
    {
        return (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                if ("getText".equals(m.getName())) return text;
                if ("isHidden".equals(m.getName())) return hidden;
                if ("getBounds".equals(m.getName())) return bounds;
                if ("getChildren".equals(m.getName())) return children;
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static ItemContainer proxyContainer(Item[] items)
    {
        return (ItemContainer) Proxy.newProxyInstance(
            ItemContainer.class.getClassLoader(),
            new Class<?>[]{ItemContainer.class},
            (p, m, a) -> "getItems".equals(m.getName()) ? items : defaultValue(m.getReturnType())
        );
    }

    private static MenuEntry proxyMenuEntry(String option, String target, MenuAction type, int id, int p0, int p1)
    {
        return (MenuEntry) Proxy.newProxyInstance(
            MenuEntry.class.getClassLoader(),
            new Class<?>[]{MenuEntry.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getOption": return option;
                    case "getTarget": return target;
                    case "getType": return type;
                    case "getIdentifier": return id;
                    case "getParam0": return p0;
                    case "getParam1": return p1;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Widget proxyWidget(String text, boolean hidden)
    {
        return (Widget) Proxy.newProxyInstance(
            Widget.class.getClassLoader(),
            new Class<?>[]{Widget.class},
            (p, m, a) -> {
                if ("getText".equals(m.getName())) return text;
                if ("isHidden".equals(m.getName())) return hidden;
                return defaultValue(m.getReturnType());
            }
        );
    }

    private static NPC proxyNpc(
        int id,
        int index,
        String name,
        int combatLevel,
        WorldPoint tile,
        String[] actions,
        Rectangle hull,
        java.util.function.Supplier<net.runelite.api.Actor> interactingSupplier)
    {
        return proxyNpcFull(id, index, name, combatLevel, tile, actions, hull, interactingSupplier, 808, 808, 0);
    }

    private static NPC proxyNpcFull(
        int id,
        int index,
        String name,
        int combatLevel,
        WorldPoint tile,
        String[] actions,
        Shape hull,
        java.util.function.Supplier<net.runelite.api.Actor> interactingSupplier,
        int poseAnim,
        int idlePoseAnim,
        int orientation)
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
                    case "getInteracting": return interactingSupplier != null ? interactingSupplier.get() : null;
                    case "getPoseAnimation": return poseAnim;
                    case "getIdlePoseAnimation": return idlePoseAnim;
                    case "getCurrentOrientation": return orientation;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static GameObject proxyGameObject(long hash, int id, WorldPoint wp, Rectangle clickbox)
    {
        return (GameObject) Proxy.newProxyInstance(
            GameObject.class.getClassLoader(),
            new Class<?>[]{GameObject.class},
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

    private static Tile proxyTile(WorldPoint wp, GameObject[] gameObjects, List<TileItem> groundItems)
    {
        return (Tile) Proxy.newProxyInstance(
            Tile.class.getClassLoader(),
            new Class<?>[]{Tile.class},
            (p, m, a) -> {
                if ("getWorldLocation".equals(m.getName())) return wp;
                if ("getGameObjects".equals(m.getName())) return gameObjects;
                if ("getGroundItems".equals(m.getName())) return groundItems;
                return defaultValue(m.getReturnType());
            }
        );
    }

    @SuppressWarnings("unchecked")
    private static WorldView proxyWorldView(int baseX, int baseY, int plane, List<NPC> npcList, Scene scene)
    {
        IndexedObjectSet<NPC> npcSet = (IndexedObjectSet<NPC>) Proxy.newProxyInstance(
            IndexedObjectSet.class.getClassLoader(),
            new Class<?>[]{IndexedObjectSet.class},
            (p, m, a) -> {
                if ("iterator".equals(m.getName())) return (Iterator<NPC>) npcList.iterator();
                return defaultValue(m.getReturnType());
            }
        );
        return (WorldView) Proxy.newProxyInstance(
            WorldView.class.getClassLoader(),
            new Class<?>[]{WorldView.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getBaseX": return baseX;
                    case "getBaseY": return baseY;
                    case "getSizeX": return 104;
                    case "getSizeY": return 104;
                    case "getPlane": return plane;
                    case "getId": return WorldView.TOPLEVEL;
                    case "npcs": return npcSet;
                    case "getScene": return scene;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );
    }

    private static Object defaultValue(Class<?> returnType)
    {
        if (!returnType.isPrimitive())
        {
            return null;
        }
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

    @Test
    void v0312QuickPrayerDecodeCoversProtectPrayersAndStandard()
    {
        // Bits 16/17/18 = PROTECT_FROM_MAGIC/MISSILES/MELEE in Prayer enum order.
        int mask = (1 << 16) | (1 << 17) | (1 << 18) | 1;
        JsonArray names = SnapshotBuilder.decodeQuickPrayers(mask);
        assertEquals(4, names.size());
        assertTrue(names.toString().contains("Protect From Magic"));
        assertTrue(names.toString().contains("Protect From Missiles"));
        assertTrue(names.toString().contains("Protect From Melee"));
        assertTrue(names.toString().contains("Thick Skin"));
        assertEquals(0, SnapshotBuilder.decodeQuickPrayers(0).size());
    }

    @Test
    void v0312QuestsCombatAndMicroReadsNullSafeWithRecentChat()
    {
        JsonObject quests = SnapshotBuilder.buildQuestsOnly(null, null, null);
        assertEquals(0, quests.getAsJsonArray("quests").size());
        assertEquals(0, quests.getAsJsonObject("summary").get("total").getAsInt());
        JsonObject filtered = SnapshotBuilder.buildQuestsOnly(null, "rune", "FINISHED");
        assertEquals(0, filtered.getAsJsonArray("quests").size());

        JsonObject combat = SnapshotBuilder.buildCombatOnly(null, java.util.Collections.emptyList());
        JsonObject c = combat.getAsJsonObject("combat");
        assertEquals(0, c.get("autocast_spell").getAsInt());
        assertEquals(0, c.getAsJsonArray("autocast_boxes").size());

        JsonObject dlg = SnapshotBuilder.buildDialogueOnly(null, java.util.Collections.emptyList());
        assertTrue(dlg.has("recent_chat"));
        JsonObject player = SnapshotBuilder.buildPlayerOnly(null, 0, java.util.Collections.emptyList());
        assertTrue(player.has("recent_chat"));

        JsonObject prayer = SnapshotBuilder.buildPrayerOnly(null);
        assertEquals(0, prayer.get("quick_prayer_mask").getAsInt());
        assertEquals(0, prayer.getAsJsonArray("quick_prayers").size());

        JsonObject snap = SnapshotBuilder.buildSnapshot(null, SnapshotBuilder.BankCache.EMPTY);
        assertTrue(snap.has("prayer"));
        assertTrue(snap.getAsJsonObject("prayer").has("quick_prayer_mask"));

        JsonObject modals = SnapshotBuilder.buildUiModalsOnly(null, null);
        assertTrue(modals.has("modal_text"));
        assertTrue(modals.has("modal_lines"));
        assertTrue(modals.has("confirmation_modal"));
    }

    @Test
    void menuNew947SkillsNecklaceParsedByTravelUiAndDialogue()
    {
        Map<String, Widget> widgets = new HashMap<>();
        widgets.put("947:3", proxyGeWidget("Where would you like to teleport to?", "", 0, null, new Rectangle(180, 110, 220, 24), null));
        Widget row1 = proxyGeWidget("1: Fishing Guild", "", 0, null, new Rectangle(180, 140, 100, 16), null);
        Widget row5 = proxyGeWidget("5: Woodcutting Guild", "", 0, null, new Rectangle(290, 158, 110, 16), null);
        widgets.put("947:9", proxyGeWidget("", "", 0, null, new Rectangle(180, 136, 220, 64), new Widget[]{row1, row5}));

        Client client = proxyModalClient(330, widgets, Collections.emptyMap(), Collections.emptyMap(), null);

        JsonObject tu = SnapshotBuilder.buildTravelUiOnly(client);
        assertEquals("spirit_tree", tu.get("active_ui").getAsString());
        JsonObject st = tu.getAsJsonObject("spirit_tree");
        assertTrue(st.get("open").getAsBoolean());
        assertEquals("Where would you like to teleport to?", st.get("title").getAsString());
        assertEquals(2, st.getAsJsonArray("options").size());
        assertEquals("5", st.getAsJsonArray("options").get(1).getAsJsonObject().get("hotkey").getAsString());
        assertEquals("Woodcutting Guild", st.getAsJsonArray("options").get(1).getAsJsonObject().get("label").getAsString());

        JsonObject dlg = SnapshotBuilder.buildDialogue(client);
        assertTrue(dlg.get("open").getAsBoolean());
        assertEquals("options", dlg.get("kind").getAsString());
        assertEquals(947, dlg.get("widget_group").getAsInt());
        assertEquals(2, dlg.getAsJsonArray("option_items").size());
        assertEquals("5", dlg.getAsJsonArray("option_items").get(1).getAsJsonObject().get("key").getAsString());
    }

    @Test
    void npcHealthTelemetryAndWidget201AutocastPickerExposed()
    {
        WorldPoint playerWp = new WorldPoint(2511, 4634, 0);
        WorldPoint bossWp = new WorldPoint(2514, 4634, 0);
        WorldPoint fadedWp = new WorldPoint(2512, 4636, 0);

        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getWorldLocation": return playerWp;
                    case "getLocalLocation": return new LocalPoint(6400, 6400);
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        NPCComposition bossComp = (NPCComposition) Proxy.newProxyInstance(
            NPCComposition.class.getClassLoader(),
            new Class<?>[]{NPCComposition.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getActions": return new String[]{"Attack", null, null, null, null};
                    case "getSize": return 3;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        NPC boss = (NPC) Proxy.newProxyInstance(
            NPC.class.getClassLoader(),
            new Class<?>[]{NPC.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return 983;
                    case "getIndex": return 42;
                    case "getName": return "Dagannoth mother";
                    case "getCombatLevel": return 100;
                    case "getWorldLocation": return bossWp;
                    case "getLocalLocation": return new LocalPoint(6800, 6400);
                    case "getInteracting": return local;
                    case "getHealthRatio": return 9;
                    case "getHealthScale": return 30;
                    case "isDead": return false;
                    case "getTransformedComposition": return bossComp;
                    case "getComposition": return bossComp;
                    case "getConvexHull": return new Rectangle(280, 140, 60, 60);
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        NPC faded = (NPC) Proxy.newProxyInstance(
            NPC.class.getClassLoader(),
            new Class<?>[]{NPC.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getId": return 987;
                    case "getIndex": return 43;
                    case "getName": return "Dagannoth mother";
                    case "getCombatLevel": return 100;
                    case "getWorldLocation": return fadedWp;
                    case "getLocalLocation": return new LocalPoint(6600, 6600);
                    case "getHealthRatio": return -1;
                    case "getHealthScale": return -1;
                    case "isDead": return false;
                    case "getConvexHull": return new Rectangle(240, 130, 50, 50);
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        WorldView view = proxyWorldView(2500, 4620, 0, Arrays.asList(boss, faded), null);

        Widget windBolt = proxyGeWidget("", "<col=ff9040>Wind Bolt</col>", 0, new String[]{"Wind Bolt"}, new Rectangle(562, 245, 24, 24), null);
        Widget cancelBtn = proxyGeWidget("", "Cancel", 0, new String[]{"Cancel"}, new Rectangle(640, 420, 40, 20), null);
        Widget pickerContainer = proxyGeWidget("", "", 0, null, new Rectangle(550, 210, 180, 240), new Widget[]{windBolt, cancelBtn});

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 5730;
                    case "getLocalPlayer": return local;
                    case "getTopLevelWorldView": return view;
                    case "getViewportXOffset": return 4;
                    case "getViewportYOffset": return 4;
                    case "getViewportWidth": return 512;
                    case "getViewportHeight": return 334;
                    case "getWidget":
                        if (a.length == 2 && ((Integer) a[0]) == 201 && ((Integer) a[1]) == 1)
                        {
                            return pickerContainer;
                        }
                        return null;
                    case "getVarbitValue":
                        return (((Integer) a[0]) == 276) ? 5 : 0;
                    default:
                        return defaultValue(m.getReturnType());
                }
            }
        );

        JsonObject entities = SnapshotBuilder.buildEntities(client, 16);
        JsonArray npcs = entities.getAsJsonArray("npcs");
        assertEquals(2, npcs.size());
        // Sorted by ascending distance: faded (dist 2) first, boss (dist 3) second.
        JsonObject first = npcs.get(0).getAsJsonObject();
        assertEquals(987, first.get("id").getAsInt());
        assertEquals(-1, first.get("health_ratio").getAsInt());
        assertEquals(-1, first.get("health_scale").getAsInt());
        assertTrue(first.get("health_pct").isJsonNull());
        assertFalse(first.get("is_dead").getAsBoolean());
        assertEquals(1, first.get("size").getAsInt());

        JsonObject second = npcs.get(1).getAsJsonObject();
        assertEquals(983, second.get("id").getAsInt());
        assertEquals(9, second.get("health_ratio").getAsInt());
        assertEquals(30, second.get("health_scale").getAsInt());
        assertEquals(30.0, second.get("health_pct").getAsDouble(), 0.01);
        assertFalse(second.get("is_dead").getAsBoolean());
        assertEquals(3, second.get("size").getAsInt());

        JsonObject combatRes = SnapshotBuilder.buildCombatOnly(client, Collections.emptyList());
        JsonObject combat = combatRes.getAsJsonObject("combat");
        assertTrue(combat.get("in_combat").getAsBoolean());
        JsonArray attackers = combat.getAsJsonArray("attackers");
        assertEquals(1, attackers.size());
        JsonObject atk = attackers.get(0).getAsJsonObject();
        assertEquals(9, atk.get("health_ratio").getAsInt());
        assertEquals(30, atk.get("health_scale").getAsInt());
        assertEquals(30.0, atk.get("health_pct").getAsDouble(), 0.01);
        assertEquals(3, atk.get("size").getAsInt());

        JsonArray pickerSpells = combat.getAsJsonArray("autocast_picker_spells");
        assertEquals(1, pickerSpells.size());
        assertEquals("Wind Bolt", pickerSpells.get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(245, pickerSpells.get(0).getAsJsonObject().getAsJsonArray("box").get(1).getAsInt());
    }

    @Test
    void buildVarsOnlyIsSafeWhenLoggedOutAndBoundsBatchReadsTo256()
    {
        // 1. Null client -> logged_in=false, empty maps, session_id present
        JsonObject nullOut = SnapshotBuilder.buildVarsOnly(null, Arrays.asList(276, 4102), Arrays.asList(172, 365));
        assertEquals(RpcHttpServer.SCHEMA_VERSION, nullOut.get("schema").getAsString());
        assertTrue(nullOut.get("ts_ms").getAsLong() > 0L);
        assertEquals(0, nullOut.get("tick").getAsInt());
        assertFalse(nullOut.get("logged_in").getAsBoolean());
        assertTrue(nullOut.has("session_id"));
        assertTrue(nullOut.get("session_id").isJsonNull());
        assertEquals(0, nullOut.getAsJsonObject("varbits").size());
        assertEquals(0, nullOut.getAsJsonObject("varps").size());

        // 2. Logged-out client -> never invokes getVarbitValue/getVarpValue
        AtomicInteger readCalls = new AtomicInteger(0);
        Client loggedOutClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGIN_SCREEN;
                    case "getTickCount": return 12;
                    case "getVarbitValue":
                    case "getVarpValue":
                        readCalls.incrementAndGet();
                        throw new AssertionError("Must not read varbits/varps when logged out");
                    default:
                        return defaultValue(m.getReturnType());
                }
            }
        );
        JsonObject loggedOut = SnapshotBuilder.buildVarsOnly(
            loggedOutClient, Arrays.asList(276), Arrays.asList(365), "sess-logged-out");
        assertFalse(loggedOut.get("logged_in").getAsBoolean());
        assertEquals(12, loggedOut.get("tick").getAsInt());
        assertEquals("sess-logged-out", loggedOut.get("session_id").getAsString());
        assertEquals(0, readCalls.get());
        assertEquals(0, loggedOut.getAsJsonObject("varbits").size());
        assertEquals(0, loggedOut.getAsJsonObject("varps").size());

        // 3. Logged-in batch read + deduplication + invalid-ID resilience + 256 cap
        Client loggedInClient = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return GameState.LOGGED_IN;
                    case "getTickCount": return 901;
                    case "getVarbitValue":
                    {
                        int id = (Integer) a[0];
                        if (id == 276) return 19;
                        if (id == 4102) return 16;
                        if (id == 999999) throw new IndexOutOfBoundsException("bad varbit");
                        return id + 1000;
                    }
                    case "getVarpValue":
                    {
                        int id = (Integer) a[0];
                        if (id == 172) return 0;
                        if (id == 365) return 7;
                        if (id == 888888) throw new ArrayIndexOutOfBoundsException("bad varp");
                        return id + 2000;
                    }
                    default:
                        return defaultValue(m.getReturnType());
                }
            }
        );

        String sid = UUID.randomUUID().toString();
        JsonObject vars = SnapshotBuilder.buildVarsOnly(
            loggedInClient,
            Arrays.asList(276, 4102, 276, -5, null, 999999),
            Arrays.asList(172, 365, 365, -1, 888888),
            sid
        );
        assertEquals(RpcHttpServer.SCHEMA_VERSION, vars.get("schema").getAsString());
        assertTrue(vars.get("ts_ms").getAsLong() > 0L);
        assertEquals(901, vars.get("tick").getAsInt());
        assertTrue(vars.get("logged_in").getAsBoolean());
        assertEquals(sid, vars.get("session_id").getAsString());

        JsonObject vb = vars.getAsJsonObject("varbits");
        assertEquals(19, vb.get("276").getAsInt());
        assertEquals(16, vb.get("4102").getAsInt());
        assertTrue(vb.get("999999").isJsonNull());
        assertFalse(vb.has("-5"));

        JsonObject vp = vars.getAsJsonObject("varps");
        assertEquals(0, vp.get("172").getAsInt());
        assertEquals(7, vp.get("365").getAsInt());
        assertTrue(vp.get("888888").isJsonNull());
        assertFalse(vp.has("-1"));

        // Verify 256 hard cap across combined varbits + varps
        List<Integer> manyVarbits = new ArrayList<>();
        List<Integer> manyVarps = new ArrayList<>();
        for (int i = 0; i < 200; i++)
        {
            manyVarbits.add(i);
        }
        for (int i = 0; i < 100; i++)
        {
            manyVarps.add(i);
        }
        JsonObject capped = SnapshotBuilder.buildVarsOnly(loggedInClient, manyVarbits, manyVarps, sid);
        assertEquals(200, capped.getAsJsonObject("varbits").size());
        assertEquals(56, capped.getAsJsonObject("varps").size());
        assertEquals(RpcHttpServer.MAX_VARS_PER_QUERY,
            capped.getAsJsonObject("varbits").size() + capped.getAsJsonObject("varps").size());
    }

    @Test
    void pluginGameTickSseEmitsSessionIdMonotonicTickTsMsLoggedInAndRotatesOnRelog() throws Exception
    {
        AtomicInteger clientTick = new AtomicInteger(100);
        AtomicReference<GameState> clientState = new AtomicReference<>(GameState.LOGGED_IN);

        Player local = (Player) Proxy.newProxyInstance(
            Player.class.getClassLoader(),
            new Class<?>[]{Player.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getWorldLocation": return new WorldPoint(3222, 3218, 0);
                    case "getAnimation": return -1;
                    case "getPoseAnimation": return 808;
                    case "getIdlePoseAnimation": return 808;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        Client client = (Client) Proxy.newProxyInstance(
            Client.class.getClassLoader(),
            new Class<?>[]{Client.class},
            (p, m, a) -> {
                switch (m.getName())
                {
                    case "getGameState": return clientState.get();
                    case "getTickCount": return clientTick.get();
                    case "getWorld": return 301;
                    case "getLocalPlayer": return local;
                    case "getBoostedSkillLevel": return 50;
                    case "getRealSkillLevel": return 50;
                    case "getEnergy": return 10000;
                    default: return defaultValue(m.getReturnType());
                }
            }
        );

        java.nio.file.Path tmpDir = java.nio.file.Files.createTempDirectory("osrs-plugin-tick-test");
        java.nio.file.Path tokenFile = tmpDir.resolve("rpc.json");
        int port;
        try (java.net.ServerSocket sock = new java.net.ServerSocket(0, 1, java.net.InetAddress.getByName("127.0.0.1")))
        {
            port = Math.min(sock.getLocalPort(), 65500);
        }

        RuneLiteRpcPlugin plugin = new RuneLiteRpcPlugin();
        plugin.setClientForTest(client);
        RpcHttpServer.StateProvider noopProvider = (RpcHttpServer.StateProvider) Proxy.newProxyInstance(
            RpcHttpServer.StateProvider.class.getClassLoader(),
            new Class<?>[]{RpcHttpServer.StateProvider.class},
            (p, m, a) -> new JsonObject()
        );
        RpcHttpServer srv = new RpcHttpServer(noopProvider, port, port + 9, tokenFile, 20, 16);
        plugin.setHttpServerForTest(srv);
        srv.start();
        try
        {
            java.net.http.HttpClient http = java.net.http.HttpClient.newBuilder()
                .connectTimeout(java.time.Duration.ofSeconds(3))
                .build();
            java.net.http.HttpRequest req = java.net.http.HttpRequest.newBuilder(
                java.net.URI.create("http://127.0.0.1:" + srv.getPort() + "/v1/events"))
                .header("Authorization", "Bearer " + srv.getToken())
                .GET()
                .build();
            java.net.http.HttpResponse<java.io.InputStream> resp = http.send(
                req, java.net.http.HttpResponse.BodyHandlers.ofInputStream());
            assertEquals(200, resp.statusCode());

            com.google.gson.Gson gson = new com.google.gson.Gson();
            try (java.io.BufferedReader reader = new java.io.BufferedReader(
                new java.io.InputStreamReader(resp.body(), java.nio.charset.StandardCharsets.UTF_8)))
            {
                assertEquals("event: connected", reader.readLine());
                String connData = reader.readLine();
                assertNotNull(connData);
                assertTrue(connData.startsWith("data: "));
                JsonObject connJson = gson.fromJson(connData.substring("data: ".length()), JsonObject.class);
                String firstSessionId = plugin.getSessionId();
                assertNotNull(UUID.fromString(firstSessionId));
                assertEquals(firstSessionId, connJson.get("session_id").getAsString());
                assertEquals("", reader.readLine());

                // Fire 4 ticks: 100, 101, 101 (stalled), 95 (regressed) -> must emit 100, 101, 102, 103
                int[] rawTicks = new int[]{100, 101, 101, 95};
                int[] expectedTicks = new int[]{100, 101, 102, 103};
                for (int i = 0; i < rawTicks.length; i++)
                {
                    clientTick.set(rawTicks[i]);
                    plugin.onGameTick(new GameTick());

                    String idLine = reader.readLine();
                    String eventLine = reader.readLine();
                    String payloadLine = reader.readLine();
                    assertEquals("", reader.readLine());

                    assertTrue(idLine.startsWith("id: "));
                    assertEquals("event: tick", eventLine);
                    JsonObject tickJson = gson.fromJson(payloadLine.substring("data: ".length()), JsonObject.class);
                    assertEquals(firstSessionId, tickJson.get("session_id").getAsString());
                    assertEquals(expectedTicks[i], tickJson.get("tick").getAsInt());
                    assertTrue(tickJson.get("ts_ms").getAsLong() > 0L);
                    assertTrue(tickJson.get("logged_in").getAsBoolean());
                }

                // Relog rotates session_id and resets monotonic tick cleanly
                GameStateChanged logoutEv = new GameStateChanged();
                logoutEv.setGameState(GameState.LOGIN_SCREEN);
                plugin.onGameStateChanged(logoutEv);
                GameStateChanged loginEv = new GameStateChanged();
                loginEv.setGameState(GameState.LOGGING_IN);
                plugin.onGameStateChanged(loginEv);

                String secondSessionId = plugin.getSessionId();
                assertNotNull(UUID.fromString(secondSessionId));
                assertNotEquals(firstSessionId, secondSessionId);

                clientState.set(GameState.LOGGED_IN);
                clientTick.set(1);
                plugin.onGameTick(new GameTick());

                assertTrue(reader.readLine().startsWith("id: "));
                assertEquals("event: tick", reader.readLine());
                String relogData = reader.readLine();
                assertEquals("", reader.readLine());
                JsonObject relogTick = gson.fromJson(relogData.substring("data: ".length()), JsonObject.class);
                assertEquals(secondSessionId, relogTick.get("session_id").getAsString());
                assertEquals(1, relogTick.get("tick").getAsInt());
                assertTrue(relogTick.get("ts_ms").getAsLong() > 0L);
                assertTrue(relogTick.get("logged_in").getAsBoolean());
            }
        }
        finally
        {
            srv.stop();
            java.nio.file.Files.deleteIfExists(tokenFile);
            java.nio.file.Files.deleteIfExists(tmpDir);
        }
    }
}
