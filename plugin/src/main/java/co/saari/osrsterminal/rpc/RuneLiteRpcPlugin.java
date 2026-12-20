package co.saari.osrsterminal.rpc;

import com.google.gson.JsonArray;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.google.inject.Provides;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.EnumMap;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;
import javax.inject.Inject;
import net.runelite.api.Actor;
import net.runelite.api.ChatMessageType;
import net.runelite.api.Client;
import net.runelite.api.GameState;
import net.runelite.api.GrandExchangeOffer;
import net.runelite.api.Hitsplat;
import net.runelite.api.InventoryID;
import net.runelite.api.Item;
import net.runelite.api.ItemContainer;
import net.runelite.api.MenuEntry;
import net.runelite.api.NPC;
import net.runelite.api.Player;
import net.runelite.api.Skill;
import net.runelite.api.WorldView;
import net.runelite.api.coords.LocalPoint;
import net.runelite.api.coords.WorldPoint;
import net.runelite.api.events.ChatMessage;
import net.runelite.api.events.DecorativeObjectDespawned;
import net.runelite.api.events.DecorativeObjectSpawned;
import net.runelite.api.events.GameObjectDespawned;
import net.runelite.api.events.GameObjectSpawned;
import net.runelite.api.events.GameStateChanged;
import net.runelite.api.events.GameTick;
import net.runelite.api.events.GrandExchangeOfferChanged;
import net.runelite.api.events.GroundObjectDespawned;
import net.runelite.api.events.GroundObjectSpawned;
import net.runelite.api.events.HitsplatApplied;
import net.runelite.api.events.ItemContainerChanged;
import net.runelite.api.events.ItemDespawned;
import net.runelite.api.events.ItemQuantityChanged;
import net.runelite.api.events.ItemSpawned;
import net.runelite.api.events.MenuOpened;
import net.runelite.api.events.MenuOptionClicked;
import net.runelite.api.events.NpcDespawned;
import net.runelite.api.events.NpcSpawned;
import net.runelite.api.events.StatChanged;
import net.runelite.api.events.VarbitChanged;
import net.runelite.api.events.WallObjectDespawned;
import net.runelite.api.events.WallObjectSpawned;
import net.runelite.client.callback.ClientThread;
import net.runelite.client.config.ConfigManager;
import net.runelite.client.eventbus.Subscribe;
import net.runelite.client.plugins.Plugin;
import net.runelite.client.plugins.PluginDescriptor;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Strictly READ-ONLY RuneLite sideload plugin exposing real-time localhost HTTP/JSON + SSE state.
 *
 * <p>Performs zero menu actions, zero Robot/input synthesis, zero credential/env inspection,
 * and emits zero plaintext account emails, tokens, or player display names.</p>
 */
@PluginDescriptor(
    name = "OSRS Terminal RPC",
    description = "Strictly read-only localhost JSON + SSE state server for terminal/CLI/MCP observation",
    tags = {"terminal", "rpc", "sse", "readonly", "observer"},
    enabledByDefault = true
)
public class RuneLiteRpcPlugin extends Plugin
{
    private static final Logger LOG = LoggerFactory.getLogger(RuneLiteRpcPlugin.class);
    private static final long CLIENT_THREAD_TIMEOUT_MS = 3000L;
    private static final int MAX_RECENT_SELECTIONS = 5;
    private static final int MAX_RECENT_CHAT = 10;
    private static final int MAX_RECENT_HITSPLATS = 5;
    private static final int MAX_RECENT_XP_DROPS = 10;
    private static final int MAX_RECENT_VARBIT_DIFFS = 50;
    private static final int SNAPSHOT_VARBIT_DIFF_LIMIT = 10;
    private static final int ANIM_LOW_ALCH = 712;
    private static final int ANIM_HIGH_ALCH = 713;

    @Inject
    private Client client;

    @Inject
    private ClientThread clientThread;

    @Inject
    private RuneLiteRpcConfig config;

    private final AtomicReference<SnapshotBuilder.BankCache> bankCache =
        new AtomicReference<>(SnapshotBuilder.BankCache.EMPTY);
    private final Object bufferLock = new Object();
    private final Deque<JsonObject> recentSelections = new ArrayDeque<>(MAX_RECENT_SELECTIONS);
    private final Deque<JsonObject> recentChat = new ArrayDeque<>(MAX_RECENT_CHAT);
    private final Deque<JsonObject> recentHitsplats = new ArrayDeque<>(MAX_RECENT_HITSPLATS);
    private final Deque<JsonObject> recentXpDrops = new ArrayDeque<>(MAX_RECENT_XP_DROPS);
    private final Deque<JsonObject> recentVarbitDiffs = new ArrayDeque<>(MAX_RECENT_VARBIT_DIFFS);
    private final SceneDeltaCache sceneCache = new SceneDeltaCache();

    private final Map<Skill, Integer> lastSkillXp = new EnumMap<>(Skill.class);
    private final Map<Integer, Map<Integer, Integer>> lastContainerCounts = new HashMap<>();
    private final Map<Integer, Integer> lastVarbits = new HashMap<>();
    private final Map<Integer, Integer> lastVarps = new HashMap<>();
    private Map<Integer, WorldPoint> prevTickNpcTiles = new HashMap<>();
    private Map<Integer, WorldPoint> currTickNpcTiles = new HashMap<>();

    private WorldPoint lastTickTile;
    private int lastTickPlane = -1;
    private int lastTickHp = -1;
    private int lastTickPrayer = -1;
    private int lastTickAnim = Integer.MIN_VALUE;
    private volatile int idleTicks = 0;
    private int ticksSinceLogin = 0;
    private volatile int lastAlchTick = -1;
    private String lastDialogueHash;
    private String lastDialogueKind = "closed";
    private boolean lastMakexOpen = false;
    private boolean lastInCutscene = false;
    private volatile String sessionId = UUID.randomUUID().toString();
    private int lastTickEmitted = -1;

    private volatile RpcHttpServer httpServer;

    @Provides
    RuneLiteRpcConfig provideConfig(ConfigManager configManager)
    {
        return configManager.getConfig(RuneLiteRpcConfig.class);
    }

    @Override
    protected void startUp() throws Exception
    {
        clearStateBuffers();
        rotateSessionId();

        int basePort = config != null ? config.basePort() : RpcHttpServer.DEFAULT_BASE_PORT;
        int maxPort = Math.min(65535, basePort + RpcHttpServer.DEFAULT_PORT_SPAN - 1);
        int entityRadius = config != null ? config.defaultEntityRadius() : 20;
        int collisionRadius = config != null ? config.defaultCollisionRadius() : 16;

        RpcHttpServer.StateProvider provider = new RpcHttpServer.StateProvider()
        {
            @Override
            public JsonObject health() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildHealth(client));
            }

            @Override
            public JsonObject snapshot() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildSnapshot(client, snapshotRuntimeState()));
            }

            @Override
            public JsonObject entities(RpcHttpServer.EntityQuery query) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildEntities(client, query, prevTickNpcTiles, sceneCache));
            }

            @Override
            public JsonObject collision(int radius) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildCollision(client, radius));
            }

            @Override
            public JsonObject player() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildPlayerOnly(client, idleTicks, lastNChat(8)));
            }

            @Override
            public JsonObject dialogue() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildDialogueOnly(client, lastNChat(8)));
            }

            @Override
            public JsonObject menu() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildMenuOnly(client, latestSelection()));
            }

            @Override
            public JsonObject varbits(int[] ids) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildVarbits(client, ids));
            }

            @Override
            public JsonObject vars(List<Integer> varbits, List<Integer> varps) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildVarsOnly(client, varbits, varps, sessionId));
            }

            @Override
            public JsonObject project(List<RpcHttpServer.TileSpec> tiles) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildProjections(client, tiles));
            }

            @Override
            public JsonObject inventory() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildInventoryOnly(client));
            }

            @Override
            public JsonObject ge() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildGeOnly(client));
            }

            @Override
            public JsonObject bank(String nameFilter) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildBankOnly(client, nameFilter));
            }

            @Override
            public JsonObject makex() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildMakexOnly(client));
            }

            @Override
            public JsonObject varbitDiffs(int sinceTick, int limit) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildVarbitDiffs(client, snapshotVarbitDiffs(sinceTick, limit)));
            }

            @Override
            public JsonObject spells() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildSpellsOnly(client, lastAlchTick));
            }

            @Override
            public JsonObject prayer() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildPrayerOnly(client));
            }

            @Override
            public JsonObject equipment() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildEquipmentOnly(client));
            }

            @Override
            public JsonObject poh() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildPohOnly(client));
            }

            @Override
            public JsonObject uiModals(Integer worldFilter) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildUiModalsOnly(client, worldFilter));
            }

            @Override
            public JsonObject travelUi() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildTravelUiOnly(client));
            }

            @Override
            public JsonObject farmingState() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildFarmingStateOnly(client));
            }

            @Override
            public JsonObject shop() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildShopOnly(client));
            }

            @Override
            public JsonObject clue() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildClueOnly(client));
            }

            @Override
            public JsonObject quests(String nameFilter, String stateFilter) throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildQuestsOnly(client, nameFilter, stateFilter));
            }

            @Override
            public JsonObject combat() throws Exception
            {
                return callOnClientThread(() -> SnapshotBuilder.buildCombatOnly(client, lastNList(recentHitsplats, MAX_RECENT_HITSPLATS)));
            }
        };

        RpcHttpServer srv = new RpcHttpServer(
            provider,
            basePort,
            maxPort,
            RpcHttpServer.defaultTokenFilePath(),
            entityRadius,
            collisionRadius
        );
        srv.setSessionId(this.sessionId);
        srv.start();
        this.httpServer = srv;
        LOG.info("RuneLiteRpcPlugin v0.3.12 started on 127.0.0.1:{}", srv.getPort());
    }

    @Override
    protected void shutDown()
    {
        RpcHttpServer srv = this.httpServer;
        this.httpServer = null;
        if (srv != null)
        {
            srv.stop();
        }
        clearStateBuffers();
        LOG.info("RuneLiteRpcPlugin stopped");
    }

    private void clearStateBuffers()
    {
        bankCache.set(SnapshotBuilder.BankCache.EMPTY);
        synchronized (bufferLock)
        {
            recentSelections.clear();
            recentChat.clear();
            recentHitsplats.clear();
            recentXpDrops.clear();
            recentVarbitDiffs.clear();
        }
        sceneCache.clear();
        lastSkillXp.clear();
        lastContainerCounts.clear();
        lastVarbits.clear();
        lastVarps.clear();
        prevTickNpcTiles = new HashMap<>();
        currTickNpcTiles = new HashMap<>();
        lastTickTile = null;
        lastTickPlane = -1;
        lastTickHp = -1;
        lastTickPrayer = -1;
        lastTickAnim = Integer.MIN_VALUE;
        idleTicks = 0;
        ticksSinceLogin = 0;
        lastAlchTick = -1;
        lastDialogueHash = null;
        lastDialogueKind = "closed";
        lastMakexOpen = false;
        lastInCutscene = false;
        lastTickEmitted = -1;
    }

    public String getSessionId()
    {
        return sessionId;
    }

    String rotateSessionId()
    {
        String next = UUID.randomUUID().toString();
        this.sessionId = next;
        this.lastTickEmitted = -1;
        RpcHttpServer srv = this.httpServer;
        if (srv != null)
        {
            srv.setSessionId(next);
        }
        return next;
    }

    void setClientForTest(Client client)
    {
        this.client = client;
    }

    void setHttpServerForTest(RpcHttpServer httpServer)
    {
        this.httpServer = httpServer;
        if (httpServer != null)
        {
            httpServer.setSessionId(this.sessionId);
        }
    }

    SnapshotBuilder.RuntimeState snapshotRuntimeState()
    {
        JsonObject lastSel;
        List<JsonObject> sels;
        List<JsonObject> chat;
        List<JsonObject> hits;
        List<JsonObject> xpDrops;
        List<JsonObject> varbitDiffs;
        synchronized (bufferLock)
        {
            lastSel = recentSelections.peekLast();
            sels = new ArrayList<>(recentSelections);
            chat = new ArrayList<>(recentChat);
            hits = new ArrayList<>(recentHitsplats);
            xpDrops = new ArrayList<>(recentXpDrops);
            varbitDiffs = tailList(recentVarbitDiffs, SNAPSHOT_VARBIT_DIFF_LIMIT);
        }
        return new SnapshotBuilder.RuntimeState(
            bankCache.get(), lastSel, sels, chat, hits, xpDrops, varbitDiffs, idleTicks);
    }

    List<JsonObject> snapshotVarbitDiffs(int sinceTick, int limit)
    {
        int capped = Math.max(1, Math.min(limit, RpcHttpServer.MAX_VARBIT_DIFF_LIMIT));
        List<JsonObject> filtered = new ArrayList<>();
        synchronized (bufferLock)
        {
            for (JsonObject row : recentVarbitDiffs)
            {
                int rowTick = row.has("tick") ? row.get("tick").getAsInt() : 0;
                if (rowTick >= sinceTick)
                {
                    filtered.add(row.deepCopy());
                }
            }
        }
        if (filtered.size() > capped)
        {
            return new ArrayList<>(filtered.subList(filtered.size() - capped, filtered.size()));
        }
        return filtered;
    }

    private static List<JsonObject> tailList(Deque<JsonObject> deque, int max)
    {
        List<JsonObject> all = new ArrayList<>(deque);
        if (all.size() <= max)
        {
            return all;
        }
        return new ArrayList<>(all.subList(all.size() - max, all.size()));
    }

    void setTicksSinceLoginForTest(int ticks)
    {
        this.ticksSinceLogin = ticks;
    }

    SceneDeltaCache getSceneCache()
    {
        return sceneCache;
    }

    int getLastAlchTick()
    {
        return lastAlchTick;
    }

    List<JsonObject> lastNChat(int n)
    {
        synchronized (bufferLock) { return lastNList(recentChat, n); }
    }

    static List<JsonObject> lastNList(Deque<JsonObject> deque, int n)
    {
        List<JsonObject> all = new ArrayList<>(deque);
        if (all.size() <= n) return all;
        return new ArrayList<>(all.subList(all.size() - n, all.size()));
    }

    private JsonObject latestSelection()
    {
        synchronized (bufferLock)
        {
            return recentSelections.peekLast();
        }
    }

    private static void appendBounded(Deque<JsonObject> deque, JsonObject item, int max)
    {
        while (deque.size() >= max)
        {
            deque.pollFirst();
        }
        deque.offerLast(item);
    }

    private JsonObject callOnClientThread(Supplier<JsonObject> supplier)
        throws InterruptedException, ExecutionException, TimeoutException
    {
        if (clientThread == null || client == null)
        {
            throw new IllegalStateException("RuneLite client not initialized");
        }
        CompletableFuture<JsonObject> future = new CompletableFuture<>();
        clientThread.invokeLater(() -> {
            try
            {
                future.complete(supplier.get());
            }
            catch (Throwable t)
            {
                future.completeExceptionally(t);
            }
        });
        return future.get(CLIENT_THREAD_TIMEOUT_MS, TimeUnit.MILLISECONDS);
    }

    @Subscribe
    public void onGameStateChanged(GameStateChanged event)
    {
        GameState state = event.getGameState();
        if (state == GameState.LOADING || state == GameState.LOGIN_SCREEN || state == GameState.HOPPING)
        {
            sceneCache.clear();
        }
        if (state == GameState.LOGIN_SCREEN || state == GameState.LOGGING_IN || state == GameState.HOPPING)
        {
            ticksSinceLogin = 0;
            lastTickPlane = -1;
            lastVarbits.clear();
            lastVarps.clear();
            rotateSessionId();
        }
    }

    @Subscribe
    public void onGameObjectSpawned(GameObjectSpawned event)
    {
        sceneCache.addObject("game", event.getTile(), event.getGameObject());
    }

    @Subscribe
    public void onGameObjectDespawned(GameObjectDespawned event)
    {
        sceneCache.removeObject("game", event.getTile(), event.getGameObject());
    }

    @Subscribe
    public void onWallObjectSpawned(WallObjectSpawned event)
    {
        sceneCache.addObject("wall", event.getTile(), event.getWallObject());
    }

    @Subscribe
    public void onWallObjectDespawned(WallObjectDespawned event)
    {
        sceneCache.removeObject("wall", event.getTile(), event.getWallObject());
    }

    @Subscribe
    public void onDecorativeObjectSpawned(DecorativeObjectSpawned event)
    {
        sceneCache.addObject("decor", event.getTile(), event.getDecorativeObject());
    }

    @Subscribe
    public void onDecorativeObjectDespawned(DecorativeObjectDespawned event)
    {
        sceneCache.removeObject("decor", event.getTile(), event.getDecorativeObject());
    }

    @Subscribe
    public void onGroundObjectSpawned(GroundObjectSpawned event)
    {
        sceneCache.addObject("ground", event.getTile(), event.getGroundObject());
    }

    @Subscribe
    public void onGroundObjectDespawned(GroundObjectDespawned event)
    {
        sceneCache.removeObject("ground", event.getTile(), event.getGroundObject());
    }

    @Subscribe
    public void onItemSpawned(ItemSpawned event)
    {
        sceneCache.addGroundItem(event.getTile(), event.getItem());
    }

    @Subscribe
    public void onItemDespawned(ItemDespawned event)
    {
        sceneCache.removeGroundItem(event.getTile(), event.getItem());
    }

    @Subscribe
    public void onItemQuantityChanged(ItemQuantityChanged event)
    {
        sceneCache.updateGroundItemQuantity(event.getTile(), event.getItem(), event.getNewQuantity());
    }

    @Subscribe
    public void onNpcSpawned(NpcSpawned event)
    {
        sceneCache.addNpc(event.getNpc());
    }

    @Subscribe
    public void onNpcDespawned(NpcDespawned event)
    {
        sceneCache.removeNpc(event.getNpc());
    }

    @Subscribe
    public void onGameTick(GameTick event)
    {
        if (client == null || client.getGameState() != GameState.LOGGED_IN)
        {
            return;
        }
        ticksSinceLogin++;
        int rawTick = client.getTickCount();
        int monotonicTick = (rawTick > lastTickEmitted) ? rawTick : (lastTickEmitted + 1);
        lastTickEmitted = monotonicTick;

        RpcHttpServer srv = this.httpServer;
        if (srv == null || !srv.isRunning())
        {
            return;
        }

        // Advance per-tick NPC tile map so /v1/entities detects tick-to-tick NPC movement.
        Player local = client.getLocalPlayer();
        WorldView npcView = local != null && local.getWorldView() != null
            ? local.getWorldView()
            : client.getTopLevelWorldView();
        Map<Integer, WorldPoint> nextNpcTiles = new HashMap<>();
        if (npcView != null)
        {
            for (NPC npc : npcView.npcs())
            {
                if (npc != null && npc.getWorldLocation() != null)
                {
                    nextNpcTiles.put(npc.getIndex(), npc.getWorldLocation());
                }
            }
        }
        prevTickNpcTiles = currTickNpcTiles;
        currTickNpcTiles = nextNpcTiles;

        WorldPoint tile = local != null ? local.getWorldLocation() : null;
        int hp = client.getBoostedSkillLevel(Skill.HITPOINTS);
        int maxHp = client.getRealSkillLevel(Skill.HITPOINTS);
        int prayer = client.getBoostedSkillLevel(Skill.PRAYER);
        int maxPrayer = client.getRealSkillLevel(Skill.PRAYER);
        int anim = local != null ? local.getAnimation() : -1;
        if (anim == ANIM_HIGH_ALCH || anim == ANIM_LOW_ALCH)
        {
            lastAlchTick = client.getTickCount();
        }

        boolean tileChanged = tile != null && !tile.equals(lastTickTile);
        boolean movedFromLastTile = tile != null && lastTickTile != null && !tile.equals(lastTickTile);
        boolean planeChanged = tile != null && lastTickPlane != -1 && tile.getPlane() != lastTickPlane;
        int prevPlane = lastTickPlane;
        boolean hpChanged = hp != lastTickHp;
        boolean prayerChanged = prayer != lastTickPrayer;
        boolean animChanged = anim != lastTickAnim;

        boolean poseBusy = local != null && local.getPoseAnimation() != local.getIdlePoseAnimation();
        if (anim != -1 || poseBusy || movedFromLastTile)
        {
            idleTicks = 0;
        }
        else
        {
            idleTicks++;
        }

        lastTickTile = tile;
        if (tile != null)
        {
            lastTickPlane = tile.getPlane();
        }
        lastTickHp = hp;
        lastTickPrayer = prayer;
        lastTickAnim = anim;

        if (planeChanged)
        {
            JsonObject planeEvent = baseEvent("plane_change");
            planeEvent.addProperty("old_plane", prevPlane);
            planeEvent.addProperty("plane", tile.getPlane());
            planeEvent.add("tile", SnapshotBuilder.triple(tile.getX(), tile.getY(), tile.getPlane()));
            srv.publishEvent("plane_change", planeEvent);
        }

        JsonObject payload = baseEvent("tick");
        payload.addProperty("tick", monotonicTick);
        payload.addProperty("world", client.getWorld());
        if (tile != null)
        {
            payload.add("tile", SnapshotBuilder.triple(tile.getX(), tile.getY(), tile.getPlane()));
        }
        else
        {
            payload.add("tile", JsonNull.INSTANCE);
        }
        payload.addProperty("hp", hp);
        payload.addProperty("max_hp", maxHp);
        payload.addProperty("prayer", prayer);
        payload.addProperty("max_prayer", maxPrayer);
        payload.addProperty("run_energy", Math.round((client.getEnergy() / 100.0) * 10.0) / 10.0);
        payload.addProperty("is_running", client.getVarpValue(173) == 1);
        payload.addProperty("animation", anim);
        payload.addProperty("is_idle", idleTicks >= 1 && anim == -1);
        payload.addProperty("idle_ticks", idleTicks);

        LocalPoint destLocal = client.getLocalDestinationLocation();
        WorldPoint destWp = null;
        if (destLocal != null)
        {
            try
            {
                destWp = WorldPoint.fromLocal(client, destLocal);
            }
            catch (Exception ignored)
            {
                destWp = null;
            }
        }
        if (destWp != null)
        {
            payload.add("destination", SnapshotBuilder.triple(destWp.getX(), destWp.getY(), destWp.getPlane()));
            if (tile != null)
            {
                int destRem = Math.max(Math.abs(tile.getX() - destWp.getX()), Math.abs(tile.getY() - destWp.getY()));
                payload.addProperty("dest_remaining", destRem);
            }
            else
            {
                payload.add("dest_remaining", JsonNull.INSTANCE);
            }
        }
        else
        {
            payload.add("destination", JsonNull.INSTANCE);
            payload.add("dest_remaining", JsonNull.INSTANCE);
        }

        Actor interacting = local != null ? local.getInteracting() : null;
        if (interacting instanceof NPC)
        {
            NPC npc = (NPC) interacting;
            JsonObject inter = new JsonObject();
            inter.addProperty("kind", "npc");
            inter.addProperty("id", npc.getId());
            inter.addProperty("index", npc.getIndex());
            inter.addProperty("name", SnapshotBuilder.sanitizeText(npc.getName()));
            payload.add("interacting", inter);
        }
        else if (interacting instanceof Player)
        {
            JsonObject inter = new JsonObject();
            inter.addProperty("kind", "player");
            payload.add("interacting", inter);
        }
        else
        {
            payload.add("interacting", JsonNull.INSTANCE);
        }

        JsonObject diffs = new JsonObject();
        diffs.addProperty("tile", tileChanged);
        diffs.addProperty("hp", hpChanged);
        diffs.addProperty("prayer", prayerChanged);
        diffs.addProperty("animation", animChanged);
        payload.add("changed", diffs);

        srv.publishEvent("tick", payload);

        // Push SSE "dialogue" event whenever dialogue hash or kind changes so dialogue_advance wakes immediately.
        JsonObject dlg = SnapshotBuilder.buildDialogue(client);
        String nextKind = dlg.has("kind") && !dlg.get("kind").isJsonNull()
            ? dlg.get("kind").getAsString()
            : "closed";
        String nextHash = dlg.has("dialogue_hash") && !dlg.get("dialogue_hash").isJsonNull()
            ? dlg.get("dialogue_hash").getAsString()
            : null;
        if (!Objects.equals(nextHash, lastDialogueHash) || !Objects.equals(nextKind, lastDialogueKind))
        {
            lastDialogueHash = nextHash;
            lastDialogueKind = nextKind;
            JsonObject dlgEvent = baseEvent("dialogue");
            dlgEvent.addProperty("kind", nextKind);
            dlgEvent.addProperty("open", dlg.get("open").getAsBoolean());
            dlgEvent.add("dialogue_hash", nextHash != null ? new com.google.gson.JsonPrimitive(nextHash) : JsonNull.INSTANCE);
            dlgEvent.add("widget_group", dlg.get("widget_group"));
            dlgEvent.addProperty("is_please_wait", dlg.get("is_please_wait").getAsBoolean());
            dlgEvent.add("speaker", dlg.get("speaker"));
            dlgEvent.add("text", dlg.get("text"));
            dlgEvent.add("options", dlg.get("options"));
            dlgEvent.add("option_items", dlg.get("option_items"));
            dlgEvent.add("continue_box", dlg.get("continue_box"));
            srv.publishEvent("dialogue", dlgEvent);
        }

        // Push SSE "makex" event whenever Make-X widget group 270 opens or closes.
        JsonObject mx = SnapshotBuilder.buildMakexObject(client);
        boolean makexOpen = mx.has("open") && mx.get("open").getAsBoolean();
        if (makexOpen != lastMakexOpen)
        {
            lastMakexOpen = makexOpen;
            JsonObject mxEvent = baseEvent("makex");
            mxEvent.addProperty("open", makexOpen);
            mxEvent.add("title", mx.get("title"));
            mxEvent.add("items", mx.get("items"));
            srv.publishEvent("makex", mxEvent);
        }

        // Push SSE "cutscene" event whenever varbit 542 (in_cutscene) flips.
        boolean inCutscene = SnapshotBuilder.isInCutscene(client);
        if (inCutscene != lastInCutscene)
        {
            lastInCutscene = inCutscene;
            JsonObject csEvent = baseEvent("cutscene");
            csEvent.addProperty("in_cutscene", inCutscene);
            srv.publishEvent("cutscene", csEvent);
        }
    }

    @Subscribe
    public void onMenuOpened(MenuOpened event)
    {
        RpcHttpServer srv = this.httpServer;
        if (srv == null || !srv.isRunning() || client == null)
        {
            return;
        }
        JsonObject payload = baseEvent("menu");
        payload.addProperty("action", "opened");
        payload.add("menu", SnapshotBuilder.buildMenuObject(true, null, event.getMenuEntries()));
        srv.publishEvent("menu", payload);
    }

    @Subscribe
    public void onMenuOptionClicked(MenuOptionClicked event)
    {
        MenuEntry entry = event.getMenuEntry();
        if (entry == null)
        {
            return;
        }
        int tick = client != null ? client.getTickCount() : 0;
        long now = System.currentTimeMillis();
        JsonObject receipt = SnapshotBuilder.serializeSelectionReceipt(entry, tick, now);
        synchronized (bufferLock)
        {
            appendBounded(recentSelections, receipt, MAX_RECENT_SELECTIONS);
        }

        RpcHttpServer srv = this.httpServer;
        if (srv == null || !srv.isRunning() || client == null)
        {
            return;
        }
        JsonObject payload = baseEvent("menu");
        payload.addProperty("action", "clicked");
        payload.add("entry", receipt.deepCopy());
        srv.publishEvent("menu", payload);
    }

    @Subscribe
    public void onChatMessage(ChatMessage event)
    {
        ChatMessageType type = event.getType();
        if (type != ChatMessageType.GAMEMESSAGE
            && type != ChatMessageType.ENGINE
            && type != ChatMessageType.SPAM)
        {
            // Strictly ignore public, private, friends, clan, and trade chat.
            return;
        }
        String sanitized = SnapshotBuilder.sanitizeText(event.getMessage());
        int tick = client != null ? client.getTickCount() : 0;
        long now = System.currentTimeMillis();

        JsonObject chatRow = new JsonObject();
        chatRow.addProperty("ts_ms", now);
        chatRow.addProperty("tick", tick);
        chatRow.addProperty("type", type.name());
        chatRow.addProperty("text", sanitized);
        synchronized (bufferLock)
        {
            appendBounded(recentChat, chatRow, MAX_RECENT_CHAT);
        }

        RpcHttpServer srv = this.httpServer;
        if (srv == null || !srv.isRunning() || client == null)
        {
            return;
        }
        if (config != null && !config.streamSystemChat())
        {
            return;
        }
        JsonObject payload = baseEvent("chat");
        payload.addProperty("chat_type", type.name());
        payload.addProperty("text", sanitized);
        payload.addProperty("message", sanitized);
        srv.publishEvent("chat", payload);
    }

    @Subscribe
    public void onHitsplatApplied(HitsplatApplied event)
    {
        if (client == null)
        {
            return;
        }
        Player local = client.getLocalPlayer();
        Hitsplat hs = event.getHitsplat();
        if (local == null || hs == null || event.getActor() != local)
        {
            return;
        }
        long now = System.currentTimeMillis();
        int tick = client.getTickCount();
        JsonObject row = new JsonObject();
        row.addProperty("ts_ms", now);
        row.addProperty("tick", tick);
        row.addProperty("amount", hs.getAmount());
        row.addProperty("type", hs.getHitsplatType());
        synchronized (bufferLock)
        {
            appendBounded(recentHitsplats, row, MAX_RECENT_HITSPLATS);
        }

        RpcHttpServer srv = this.httpServer;
        if (srv != null && srv.isRunning())
        {
            JsonObject payload = baseEvent("combat");
            payload.add("hitsplat", row.deepCopy());
            srv.publishEvent("combat", payload);
        }
    }

    @Subscribe
    public void onStatChanged(StatChanged event)
    {
        Skill skill = event.getSkill();
        if (skill == null || skill == Skill.OVERALL)
        {
            return;
        }
        int newXp = event.getXp();
        Integer prevXp = lastSkillXp.put(skill, newXp);
        if (prevXp == null || newXp <= prevXp)
        {
            // Skip initial login baseline and non-positive deltas.
            return;
        }

        int xpDelta = newXp - prevXp;
        long now = System.currentTimeMillis();
        int tick = client != null ? client.getTickCount() : 0;
        if (skill == Skill.MAGIC && (xpDelta == 65 || xpDelta == 31))
        {
            lastAlchTick = tick;
        }

        JsonObject drop = new JsonObject();
        drop.addProperty("ts_ms", now);
        drop.addProperty("tick", tick);
        drop.addProperty("skill", skill.getName());
        drop.addProperty("xp_delta", xpDelta);
        drop.addProperty("xp_total", newXp);
        drop.addProperty("level", event.getLevel());

        synchronized (bufferLock)
        {
            appendBounded(recentXpDrops, drop, MAX_RECENT_XP_DROPS);
        }

        RpcHttpServer srv = this.httpServer;
        if (srv != null && srv.isRunning())
        {
            JsonObject payload = baseEvent("xp_drop");
            payload.addProperty("skill", skill.getName());
            payload.addProperty("xp_delta", xpDelta);
            payload.addProperty("xp_total", newXp);
            payload.addProperty("level", event.getLevel());
            srv.publishEvent("xp_drop", payload);
        }
    }

    @Subscribe
    public void onItemContainerChanged(ItemContainerChanged event)
    {
        int containerId = event.getContainerId();
        ItemContainer container = event.getItemContainer();
        if (container == null)
        {
            return;
        }

        String kind = classifyContainer(containerId);
        if (kind == null)
        {
            return;
        }

        if (containerId == InventoryID.BANK.getId())
        {
            int tick = client != null ? client.getTickCount() : 0;
            bankCache.set(SnapshotBuilder.captureBankCache(container, tick));
        }

        RpcHttpServer srv = this.httpServer;
        if (srv == null || !srv.isRunning())
        {
            return;
        }

        Map<Integer, Integer> nextCounts = aggregateItemCounts(container);
        Map<Integer, Integer> prevCounts = lastContainerCounts.put(containerId, nextCounts);

        JsonArray deltas = computeItemDeltas(prevCounts, nextCounts);
        if (prevCounts != null && deltas.size() == 0)
        {
            return;
        }

        JsonObject payload = baseEvent("inventory");
        payload.addProperty("container", kind);
        payload.addProperty("container_id", containerId);
        payload.add("deltas", deltas);
        if (!"bank".equals(kind))
        {
            payload.add("items", SnapshotBuilder.buildItemList(container));
        }
        srv.publishEvent("inventory", payload);
    }

    @Subscribe
    public void onGrandExchangeOfferChanged(GrandExchangeOfferChanged event)
    {
        RpcHttpServer srv = this.httpServer;
        GrandExchangeOffer offer = event.getOffer();
        if (srv == null || !srv.isRunning() || offer == null)
        {
            return;
        }
        JsonObject payload = baseEvent("ge");
        payload.add("offer", SnapshotBuilder.serializeGeOffer(event.getSlot(), offer));
        srv.publishEvent("ge", payload);
    }

    @Subscribe
    public void onVarbitChanged(VarbitChanged event)
    {
        int varbitId = event.getVarbitId();
        int varpId = event.getVarpId();
        int newVal = event.getValue();

        Integer oldVal = (varbitId >= 0)
            ? lastVarbits.put(varbitId, newVal)
            : lastVarps.put(varpId, newVal);

        // Seed baseline cleanly and skip initial login burst until ticksSinceLogin >= 2.
        if (ticksSinceLogin < 2 || oldVal == null || oldVal == newVal)
        {
            return;
        }

        long now = System.currentTimeMillis();
        int tick = client != null ? client.getTickCount() : 0;

        JsonObject diffRow = new JsonObject();
        diffRow.addProperty("ts_ms", now);
        diffRow.addProperty("tick", tick);
        diffRow.addProperty("varbit_id", varbitId);
        diffRow.addProperty("varp_id", varpId);
        diffRow.addProperty("old_val", oldVal);
        diffRow.addProperty("new_val", newVal);

        synchronized (bufferLock)
        {
            appendBounded(recentVarbitDiffs, diffRow, MAX_RECENT_VARBIT_DIFFS);
        }

        if (config != null && !config.streamVarbits())
        {
            return;
        }

        RpcHttpServer srv = this.httpServer;
        if (srv == null || !srv.isRunning())
        {
            return;
        }

        JsonObject payload = baseEvent("varbit_diff");
        payload.addProperty("varbit_id", varbitId);
        payload.addProperty("varp_id", varpId);
        payload.addProperty("old_val", oldVal);
        payload.addProperty("new_val", newVal);
        srv.publishEvent("varbit_diff", payload);
    }

    private JsonObject baseEvent(String type)
    {
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        JsonObject obj = new JsonObject();
        obj.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        obj.addProperty("type", type);
        obj.addProperty("session_id", this.sessionId);
        obj.addProperty("ts_ms", System.currentTimeMillis());
        obj.addProperty("tick", client != null ? client.getTickCount() : 0);
        obj.addProperty("logged_in", loggedIn);
        return obj;
    }

    private static String classifyContainer(int containerId)
    {
        if (containerId == InventoryID.INVENTORY.getId())
        {
            return "inventory";
        }
        if (containerId == InventoryID.EQUIPMENT.getId())
        {
            return "equipment";
        }
        if (containerId == InventoryID.BANK.getId())
        {
            return "bank";
        }
        return null;
    }

    private static Map<Integer, Integer> aggregateItemCounts(ItemContainer container)
    {
        Map<Integer, Integer> counts = new HashMap<>();
        Item[] items = container.getItems();
        if (items == null)
        {
            return counts;
        }
        for (Item item : items)
        {
            if (item == null || item.getId() < 0 || item.getQuantity() <= 0)
            {
                continue;
            }
            counts.merge(item.getId(), item.getQuantity(), Integer::sum);
        }
        return counts;
    }

    static JsonArray computeItemDeltas(Map<Integer, Integer> prev, Map<Integer, Integer> next)
    {
        JsonArray deltas = new JsonArray();
        Map<Integer, Integer> safePrev = prev != null ? prev : java.util.Collections.emptyMap();
        Map<Integer, Integer> safeNext = next != null ? next : java.util.Collections.emptyMap();

        for (Map.Entry<Integer, Integer> e : safeNext.entrySet())
        {
            int id = e.getKey();
            int after = e.getValue();
            int before = safePrev.getOrDefault(id, 0);
            if (after != before)
            {
                JsonObject d = new JsonObject();
                d.addProperty("id", id);
                d.addProperty("delta", after - before);
                d.addProperty("qty", after);
                deltas.add(d);
            }
        }
        for (Map.Entry<Integer, Integer> e : safePrev.entrySet())
        {
            int id = e.getKey();
            if (!safeNext.containsKey(id))
            {
                JsonObject d = new JsonObject();
                d.addProperty("id", id);
                d.addProperty("delta", -e.getValue());
                d.addProperty("qty", 0);
                deltas.add(d);
            }
        }
        return deltas;
    }
}
