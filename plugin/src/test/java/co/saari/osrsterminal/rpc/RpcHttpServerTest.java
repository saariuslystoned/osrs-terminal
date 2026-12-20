package co.saari.osrsterminal.rpc;

import com.google.gson.Gson;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileSystems;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermission;
import java.time.Duration;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import static org.junit.jupiter.api.Assertions.*;

class RpcHttpServerTest
{
    private static final Gson GSON = new Gson();

    @TempDir
    Path tempDir;

    private RpcHttpServer server;
    private RpcHttpServer secondaryServer;

    @AfterEach
    void tearDown()
    {
        if (secondaryServer != null)
        {
            secondaryServer.stop();
            secondaryServer = null;
        }
        if (server != null)
        {
            server.stop();
            server = null;
        }
    }

    private static RpcHttpServer.StateProvider stubProvider(
        AtomicReference<RpcHttpServer.EntityQuery> lastEntityQuery,
        AtomicInteger lastCollisionRadius,
        AtomicReference<int[]> lastVarbitIds,
        AtomicReference<List<RpcHttpServer.TileSpec>> lastProjectTiles)
    {
        return new RpcHttpServer.StateProvider()
        {
            @Override
            public JsonObject health()
            {
                return SnapshotBuilder.buildHealth(42, true, 301);
            }

            @Override
            public JsonObject snapshot()
            {
                JsonObject snap = SnapshotBuilder.buildSnapshot(null, SnapshotBuilder.RuntimeState.EMPTY);
                snap.addProperty("tick", 42);
                snap.addProperty("logged_in", true);
                snap.addProperty("world", 301);
                return snap;
            }

            @Override
            public JsonObject entities(RpcHttpServer.EntityQuery query)
            {
                if (lastEntityQuery != null)
                {
                    lastEntityQuery.set(query);
                }
                JsonObject out = new JsonObject();
                out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
                out.addProperty("radius", query.getRadius());
                out.addProperty("actionable", query.isActionable());
                out.addProperty("limit", query.getLimit());
                if (query.getNameFilter() != null)
                {
                    out.addProperty("name", query.getNameFilter());
                }
                out.add("npcs", new JsonArray());
                out.add("objects", new JsonArray());
                out.add("ground_items", new JsonArray());
                return out;
            }

            @Override
            public JsonObject collision(int radius)
            {
                if (lastCollisionRadius != null)
                {
                    lastCollisionRadius.set(radius);
                }
                return SnapshotBuilder.buildCollisionPayload(42, 3200, 3200, 0, 2, 2, new int[][]{{0, 1}, {2, 3}});
            }

            @Override
            public JsonObject player()
            {
                JsonObject out = SnapshotBuilder.buildPlayerOnly(null);
                out.addProperty("tick", 42);
                out.addProperty("logged_in", true);
                out.addProperty("world", 301);
                return out;
            }

            @Override
            public JsonObject dialogue()
            {
                JsonObject out = SnapshotBuilder.buildDialogueOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject menu()
            {
                JsonObject out = SnapshotBuilder.buildMenuOnly(null, null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject varbits(int[] ids)
            {
                if (lastVarbitIds != null)
                {
                    lastVarbitIds.set(ids);
                }
                JsonObject out = new JsonObject();
                out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
                out.addProperty("ts_ms", System.currentTimeMillis());
                out.addProperty("tick", 42);
                JsonObject map = new JsonObject();
                for (int id : ids)
                {
                    map.addProperty(String.valueOf(id), id % 7);
                }
                out.add("varbits", map);
                return out;
            }

            @Override
            public JsonObject vars(List<Integer> varbits, List<Integer> varps)
            {
                JsonObject out = new JsonObject();
                out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
                out.addProperty("ts_ms", System.currentTimeMillis());
                out.addProperty("tick", 42);
                out.addProperty("logged_in", true);
                out.addProperty("session_id", "stub-session-uuid");
                JsonObject vbMap = new JsonObject();
                for (Integer id : varbits)
                {
                    vbMap.addProperty(String.valueOf(id), id % 11);
                }
                JsonObject vpMap = new JsonObject();
                for (Integer id : varps)
                {
                    vpMap.addProperty(String.valueOf(id), id % 13);
                }
                out.add("varbits", vbMap);
                out.add("varps", vpMap);
                return out;
            }

            @Override
            public JsonObject project(List<RpcHttpServer.TileSpec> tiles)
            {
                if (lastProjectTiles != null)
                {
                    lastProjectTiles.set(tiles);
                }
                JsonObject out = SnapshotBuilder.buildProjections(null, tiles);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject inventory()
            {
                JsonObject out = SnapshotBuilder.buildInventoryOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject ge()
            {
                JsonObject out = SnapshotBuilder.buildGeOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject bank(String nameFilter)
            {
                JsonObject out = SnapshotBuilder.buildBankOnly(null, nameFilter);
                out.addProperty("tick", 42);
                if (nameFilter != null)
                {
                    out.addProperty("name_filter", nameFilter);
                }
                return out;
            }

            @Override
            public JsonObject makex()
            {
                JsonObject out = SnapshotBuilder.buildMakexOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject varbitDiffs(int sinceTick, int limit)
            {
                JsonObject d = new JsonObject();
                d.addProperty("ts_ms", System.currentTimeMillis());
                d.addProperty("tick", Math.max(42, sinceTick));
                d.addProperty("varbit_id", 62);
                d.addProperty("varp_id", 107);
                d.addProperty("old_val", 0);
                d.addProperty("new_val", 1);
                JsonObject out = SnapshotBuilder.buildVarbitDiffs(null, java.util.Collections.singletonList(d));
                out.addProperty("tick", 42);
                out.addProperty("since_tick", sinceTick);
                out.addProperty("limit", limit);
                return out;
            }

            @Override
            public JsonObject spells()
            {
                JsonObject out = SnapshotBuilder.buildSpellsOnly(null, -1);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject prayer()
            {
                JsonObject out = SnapshotBuilder.buildPrayerOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject equipment()
            {
                JsonObject out = SnapshotBuilder.buildEquipmentOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject poh()
            {
                JsonObject out = SnapshotBuilder.buildPohOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject uiModals(Integer worldFilter)
            {
                JsonObject out = SnapshotBuilder.buildUiModalsOnly(null, worldFilter);
                out.addProperty("tick", 42);
                if (worldFilter != null)
                {
                    out.addProperty("world_filter", worldFilter);
                }
                return out;
            }

            @Override
            public JsonObject travelUi()
            {
                JsonObject out = SnapshotBuilder.buildTravelUiOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject farmingState()
            {
                JsonObject out = SnapshotBuilder.buildFarmingStateOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject shop()
            {
                JsonObject out = SnapshotBuilder.buildShopOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject clue()
            {
                JsonObject out = SnapshotBuilder.buildClueOnly(null);
                out.addProperty("tick", 42);
                return out;
            }

            @Override
            public JsonObject quests(String nameFilter, String stateFilter)
            {
                return SnapshotBuilder.buildQuestsOnly(null, nameFilter, stateFilter);
            }

            @Override
            public JsonObject combat()
            {
                return SnapshotBuilder.buildCombatOnly(null, java.util.Collections.emptyList());
            }
        };
    }

    private static int findFreePortBlock() throws Exception
    {
        try (ServerSocket sock = new ServerSocket(0, 1, java.net.InetAddress.getByName("127.0.0.1")))
        {
            int port = sock.getLocalPort();
            return Math.min(port, 65500);
        }
    }

    @Test
    void originValidationAllowsOnlyExactLocalhostOrigins()
    {
        assertTrue(RpcHttpServer.isAllowedOrigin(null));
        assertTrue(RpcHttpServer.isAllowedOrigin("http://localhost"));
        assertTrue(RpcHttpServer.isAllowedOrigin("http://localhost:3000"));
        assertTrue(RpcHttpServer.isAllowedOrigin("https://localhost:8443"));
        assertTrue(RpcHttpServer.isAllowedOrigin("http://127.0.0.1"));
        assertTrue(RpcHttpServer.isAllowedOrigin("http://127.0.0.1:37800"));
        assertTrue(RpcHttpServer.isAllowedOrigin("https://127.0.0.1:443"));
        assertTrue(RpcHttpServer.isAllowedOrigin("http://[::1]:37800"));

        assertFalse(RpcHttpServer.isAllowedOrigin(""));
        assertFalse(RpcHttpServer.isAllowedOrigin("null"));
        assertFalse(RpcHttpServer.isAllowedOrigin("file:///tmp/evil.html"));
        assertFalse(RpcHttpServer.isAllowedOrigin("http://evil.com"));
        assertFalse(RpcHttpServer.isAllowedOrigin("https://evil.com:37800"));
        assertFalse(RpcHttpServer.isAllowedOrigin("http://localhost.evil.com"));
        assertFalse(RpcHttpServer.isAllowedOrigin("http://127.0.0.1.evil.com"));
        assertFalse(RpcHttpServer.isAllowedOrigin("http://user@localhost:37800"));
        assertFalse(RpcHttpServer.isAllowedOrigin("http://localhost:37800/path"));
        assertFalse(RpcHttpServer.isAllowedOrigin("ws://localhost:37800"));
    }

    @Test
    void writesTokenFileWithMode0600AndExpectedMetadata() throws Exception
    {
        Path tokenFile = tempDir.resolve(".runelite/osrs-terminal-rpc.json");
        int basePort = findFreePortBlock();
        server = new RpcHttpServer(stubProvider(null, null, null, null), basePort, basePort + 9, tokenFile, 20, 16);
        server.start();

        assertTrue(Files.isRegularFile(tokenFile));
        if (FileSystems.getDefault().supportedFileAttributeViews().contains("posix"))
        {
            Set<PosixFilePermission> perms = Files.getPosixFilePermissions(tokenFile);
            assertEquals(
                EnumSet.of(PosixFilePermission.OWNER_READ, PosixFilePermission.OWNER_WRITE),
                perms,
                "Token file must be strictly 0600 (rw-------)"
            );
        }

        JsonObject meta = GSON.fromJson(Files.readString(tokenFile, StandardCharsets.UTF_8), JsonObject.class);
        assertEquals(server.getPort(), meta.get("port").getAsInt());
        assertEquals(server.getToken(), meta.get("token").getAsString());
        assertEquals(64, meta.get("token").getAsString().length());
        assertTrue(meta.get("token").getAsString().matches("[0-9a-f]{64}"));
        assertEquals(ProcessHandle.current().pid(), meta.get("pid").getAsLong());
        assertTrue(meta.get("started_at_ms").getAsLong() > 0L);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, meta.get("schema").getAsString());

        server.stop();
        assertFalse(Files.exists(tokenFile), "Owned token file should be cleaned up on stop");
    }

    @Test
    void enforcesAuthOriginMethodAndRoutesOnV1Endpoints() throws Exception
    {
        Path tokenFile = tempDir.resolve("rpc.json");
        int basePort = findFreePortBlock();
        AtomicReference<RpcHttpServer.EntityQuery> entityQuery = new AtomicReference<>();
        AtomicInteger collisionRadius = new AtomicInteger(-1);
        AtomicReference<int[]> varbitIds = new AtomicReference<>();
        AtomicReference<List<RpcHttpServer.TileSpec>> projectTiles = new AtomicReference<>();

        server = new RpcHttpServer(
            stubProvider(entityQuery, collisionRadius, varbitIds, projectTiles),
            basePort,
            basePort + 9,
            tokenFile,
            20,
            16
        );
        server.start();

        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
        String baseUrl = "http://127.0.0.1:" + server.getPort();
        String auth = "Bearer " + server.getToken();

        // 1. Missing Authorization -> 401
        HttpResponse<String> noAuth = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/health")).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(401, noAuth.statusCode());

        // 2. Wrong Authorization -> 401
        HttpResponse<String> badAuth = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/health"))
                .header("Authorization", "Bearer deadbeef")
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(401, badAuth.statusCode());

        // 3. Non-localhost Origin -> 403 even with valid Bearer token
        HttpResponse<String> badOrigin = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/health"))
                .header("Authorization", auth)
                .header("Origin", "https://evil.example")
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(403, badOrigin.statusCode());

        // 4. Localhost Origin + valid Bearer -> 200
        HttpResponse<String> okHealth = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/health"))
                .header("Authorization", auth)
                .header("Origin", "http://localhost:5173")
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, okHealth.statusCode());
        JsonObject healthJson = GSON.fromJson(okHealth.body(), JsonObject.class);
        assertTrue(healthJson.get("ok").getAsBoolean());
        assertEquals(RpcHttpServer.SCHEMA_VERSION, healthJson.get("schema").getAsString());
        assertEquals(42, healthJson.get("tick").getAsInt());
        assertEquals(301, healthJson.get("world").getAsInt());

        // 5. POST rejected with 405 (strictly read-only)
        HttpResponse<String> postResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/snapshot"))
                .header("Authorization", auth)
                .POST(HttpRequest.BodyPublishers.ofString("{}"))
                .build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(405, postResp.statusCode());

        // 6. GET /v1/snapshot includes v0.2 fields
        HttpResponse<String> snapResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/snapshot"))
                .header("Authorization", auth)
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, snapResp.statusCode());
        JsonObject snap = GSON.fromJson(snapResp.body(), JsonObject.class);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, snap.get("schema").getAsString());
        assertTrue(snap.has("player"));
        assertTrue(snap.has("skills"));
        assertTrue(snap.has("inventory"));
        assertTrue(snap.has("equipment"));
        assertTrue(snap.has("bank"));
        assertTrue(snap.has("ge_offers"));
        assertTrue(snap.has("menu"));
        assertTrue(snap.has("last_selection"));
        assertTrue(snap.has("recent_selections"));
        assertTrue(snap.has("dialogue"));
        assertTrue(snap.has("input_prompt"));
        assertTrue(snap.has("recent_chat"));
        assertTrue(snap.has("dismissible_npcs"));
        assertTrue(snap.has("combat"));
        assertTrue(snap.has("window"));

        // 7. GET /v1/entities with v0.2 filters + validation
        HttpResponse<String> entResp = http.send(
            HttpRequest.newBuilder(URI.create(
                baseUrl + "/v1/entities?radius=12&actionable=false&name=Sedridor&tile=3104,9571,0&limit=16"))
                .header("Authorization", auth)
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, entResp.statusCode());
        RpcHttpServer.EntityQuery captured = entityQuery.get();
        assertNotNull(captured);
        assertEquals(12, captured.getRadius());
        assertFalse(captured.isActionable());
        assertEquals("Sedridor", captured.getNameFilter());
        assertArrayEquals(new int[]{3104, 9571, 0}, captured.getTileFilter());
        assertEquals(16, captured.getLimit());

        // Default actionable is true, max radius clamped to 48
        HttpResponse<String> entDefaultResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/entities?radius=999"))
                .header("Authorization", auth)
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, entDefaultResp.statusCode());
        assertTrue(entityQuery.get().isActionable());
        assertEquals(48, entityQuery.get().getRadius());
        assertEquals(64, entityQuery.get().getLimit());

        // Invalid radius / tile -> 400
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/entities?radius=abc"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/entities?tile=1,2,9"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());

        // 8. GET /v1/collision?radius=8
        HttpResponse<String> colResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/collision?radius=8"))
                .header("Authorization", auth)
                .GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, colResp.statusCode());
        assertEquals(8, collisionRadius.get());
        JsonObject colJson = GSON.fromJson(colResp.body(), JsonObject.class);
        assertEquals(2, colJson.get("width").getAsInt());
        assertEquals(2, colJson.get("height").getAsInt());
        assertEquals(2, colJson.getAsJsonArray("flags").size());

        // 9. v0.2..v0.3.9 micro-endpoints
        for (String micro : new String[]{
            "/v1/player", "/v1/dialogue", "/v1/menu", "/v1/varbits?ids=62,107",
            "/v1/vars?varbits=276,4102&varps=172,365",
            "/v1/project?tiles=3200,3200;3210,3205,1", "/v1/inventory", "/v1/ge", "/v1/bank", "/v1/makex",
            "/v1/varbit-diffs", "/v1/spells", "/v1/prayer", "/v1/equipment", "/v1/poh", "/v1/ui-modals",
            "/v1/travel-ui", "/v1/farming-state", "/v1/shop", "/v1/clue"})
        {
            assertEquals(401, http.send(
                HttpRequest.newBuilder(URI.create(baseUrl + micro)).GET().build(),
                HttpResponse.BodyHandlers.ofString()).statusCode(), "Missing auth must fail on " + micro);
            assertEquals(403, http.send(
                HttpRequest.newBuilder(URI.create(baseUrl + micro))
                    .header("Authorization", auth)
                    .header("Origin", "https://attacker.test")
                    .GET().build(),
                HttpResponse.BodyHandlers.ofString()).statusCode(), "Bad origin must fail on " + micro);
            assertEquals(405, http.send(
                HttpRequest.newBuilder(URI.create(baseUrl + micro))
                    .header("Authorization", auth)
                    .POST(HttpRequest.BodyPublishers.ofString("{}"))
                    .build(),
                HttpResponse.BodyHandlers.ofString()).statusCode(), "POST must fail on " + micro);
        }

        JsonObject playerJson = GSON.fromJson(http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/player")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).body(), JsonObject.class);
        assertTrue(playerJson.has("player"));
        assertFalse(playerJson.has("inventory"));

        JsonObject dlgJson = GSON.fromJson(http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/dialogue")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).body(), JsonObject.class);
        assertTrue(dlgJson.has("dialogue"));
        assertTrue(dlgJson.has("input_prompt"));

        JsonObject menuJson = GSON.fromJson(http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/menu")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).body(), JsonObject.class);
        assertTrue(menuJson.has("menu"));
        assertTrue(menuJson.has("last_selection"));
        assertTrue(menuJson.has("client_pointer"));

        HttpResponse<String> varbitsResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbits?ids=62,107"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, varbitsResp.statusCode());
        assertArrayEquals(new int[]{62, 107}, varbitIds.get());
        JsonObject varbitsJson = GSON.fromJson(varbitsResp.body(), JsonObject.class);
        assertEquals(6, varbitsJson.getAsJsonObject("varbits").get("62").getAsInt());
        assertEquals(2, varbitsJson.getAsJsonObject("varbits").get("107").getAsInt());

        // Invalid varbit queries -> 400 (missing, negative, >64 IDs)
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbits")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbits?ids=-1,5")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        StringBuilder tooMany = new StringBuilder();
        for (int i = 0; i < 65; i++)
        {
            if (i > 0) tooMany.append(',');
            tooMany.append(i);
        }
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbits?ids=" + tooMany))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());

        // 10. GET /v1/project?tiles=... (valid ';' and '|' separators + 400 on missing/malformed/>32)
        HttpResponse<String> projResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/project?tiles=3200,3200;3210,3205,1"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, projResp.statusCode());
        assertNotNull(projectTiles.get());
        assertEquals(2, projectTiles.get().size());
        assertEquals(3200, projectTiles.get().get(0).getX());
        assertNull(projectTiles.get().get(0).getPlane());
        assertEquals(Integer.valueOf(1), projectTiles.get().get(1).getPlane());
        JsonObject projJson = GSON.fromJson(projResp.body(), JsonObject.class);
        assertTrue(projJson.get("exact").getAsBoolean());
        assertEquals(2, projJson.getAsJsonArray("projections").size());

        // Pipe separator (URL-encoded %7C)
        HttpResponse<String> pipeResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/project?tiles=3200,3200%7C3202,3202,0"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, pipeResp.statusCode());
        assertEquals(2, projectTiles.get().size());

        // Invalid /v1/project queries -> 400
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/project")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/project?tiles=3200,abc")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/project?tiles=3200,3200,9")).header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        StringBuilder tooManyTiles = new StringBuilder();
        for (int i = 0; i < 33; i++)
        {
            if (i > 0) tooManyTiles.append(';');
            tooManyTiles.append(3200 + i).append(',').append(3200);
        }
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/project?tiles=" + tooManyTiles))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());

        // 11. GET /v1/inventory
        HttpResponse<String> invResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/inventory"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, invResp.statusCode());
        JsonObject invJson = GSON.fromJson(invResp.body(), JsonObject.class);
        assertTrue(invJson.has("inventory"));
        assertTrue(invJson.has("inventory_meta"));
        assertTrue(invJson.has("active_tab"));
        assertTrue(invJson.has("tabs"));
        assertEquals(28, invJson.getAsJsonObject("inventory_meta").get("free_slots").getAsInt());

        // 12. GET /v1/ge
        HttpResponse<String> geResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/ge"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, geResp.statusCode());
        JsonObject geJson = GSON.fromJson(geResp.body(), JsonObject.class);
        assertFalse(geJson.get("open").getAsBoolean());
        assertEquals("closed", geJson.get("mode").getAsString());
        assertEquals(8, geJson.getAsJsonArray("slots").size());
        assertTrue(geJson.has("setup"));
        assertTrue(geJson.has("search_results"));
        assertTrue(geJson.has("input_prompt"));
        assertEquals(0, geJson.get("inventory_coins").getAsInt());

        // 13. GET /v1/bank[?name=...]
        HttpResponse<String> bankResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/bank?name=rune"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, bankResp.statusCode());
        JsonObject bankJson = GSON.fromJson(bankResp.body(), JsonObject.class);
        assertFalse(bankJson.get("open").getAsBoolean());
        assertEquals("1", bankJson.get("withdraw_mode").getAsString());
        assertFalse(bankJson.get("withdraw_as_note").getAsBoolean());
        assertEquals("rune", bankJson.get("name_filter").getAsString());
        assertTrue(bankJson.has("controls"));
        assertTrue(bankJson.has("visible_items"));

        // 14. GET /v1/makex
        HttpResponse<String> makexResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/makex"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, makexResp.statusCode());
        JsonObject makexJson = GSON.fromJson(makexResp.body(), JsonObject.class);
        assertFalse(makexJson.get("open").getAsBoolean());
        assertEquals("", makexJson.get("title").getAsString());
        assertEquals(0, makexJson.getAsJsonArray("items").size());

        // 15. GET /v1/varbit-diffs[?since_tick=N&limit=50]
        HttpResponse<String> vdResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbit-diffs?since_tick=10&limit=5"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, vdResp.statusCode());
        JsonObject vdJson = GSON.fromJson(vdResp.body(), JsonObject.class);
        assertEquals(10, vdJson.get("since_tick").getAsInt());
        assertEquals(5, vdJson.get("limit").getAsInt());
        assertEquals(1, vdJson.getAsJsonArray("diffs").size());
        assertEquals(62, vdJson.getAsJsonArray("diffs").get(0).getAsJsonObject().get("varbit_id").getAsInt());

        // Invalid since_tick / limit -> 400
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbit-diffs?since_tick=-1"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/varbit-diffs?limit=abc"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());

        // 16. GET /v1/spells and GET /v1/prayer
        HttpResponse<String> spellsResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/spells"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, spellsResp.statusCode());
        JsonObject spellsJson = GSON.fromJson(spellsResp.body(), JsonObject.class);
        assertEquals("standard", spellsJson.get("spellbook").getAsString());
        assertTrue(spellsJson.has("alch_cooldown_ticks"));
        assertTrue(spellsJson.has("spells"));

        HttpResponse<String> prayerResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/prayer"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, prayerResp.statusCode());
        JsonObject prayerJson = GSON.fromJson(prayerResp.body(), JsonObject.class);
        assertTrue(prayerJson.has("prayer_points"));
        assertTrue(prayerJson.has("quick_prayer_active"));
        assertTrue(prayerJson.has("active_prayers"));
        assertTrue(prayerJson.has("prayers"));

        // 17. GET /v1/equipment
        HttpResponse<String> equipResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/equipment"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, equipResp.statusCode());
        JsonObject equipJson = GSON.fromJson(equipResp.body(), JsonObject.class);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, equipJson.get("schema").getAsString());
        assertFalse(equipJson.get("equipment_tab_open").getAsBoolean());
        assertTrue(equipJson.has("equipment_tab_box"));
        assertTrue(equipJson.getAsJsonArray("equipment").size() == 0);

        // 18. GET /v1/poh & GET /v1/ui-modals[?world=N]
        HttpResponse<String> pohResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/poh"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, pohResp.statusCode());
        JsonObject pohJson = GSON.fromJson(pohResp.body(), JsonObject.class);
        assertEquals("closed", pohJson.get("mode").getAsString());
        assertTrue(pohJson.has("house_board"));
        assertTrue(pohJson.has("portal_nexus"));
        assertTrue(pohJson.has("jewellery_box"));

        HttpResponse<String> modalsResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/ui-modals?world=330"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, modalsResp.statusCode());
        JsonObject modalsJson = GSON.fromJson(modalsResp.body(), JsonObject.class);
        assertFalse(modalsJson.get("in_cutscene").getAsBoolean());
        assertEquals(330, modalsJson.get("world_filter").getAsInt());
        assertTrue(modalsJson.has("quest_scroll"));
        assertTrue(modalsJson.has("welcome_screen"));
        assertTrue(modalsJson.has("world_switcher"));

        // Invalid ?world= param -> 400
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/ui-modals?world=abc"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());
        assertEquals(400, http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/ui-modals?world=0"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()).statusCode());

        // 19. GET /v1/travel-ui
        HttpResponse<String> travelResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/travel-ui"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, travelResp.statusCode());
        JsonObject travelJson = GSON.fromJson(travelResp.body(), JsonObject.class);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, travelJson.get("schema").getAsString());
        assertEquals("none", travelJson.get("active_ui").getAsString());
        assertTrue(travelJson.has("fairy_ring"));
        assertTrue(travelJson.has("spirit_tree"));
        assertTrue(travelJson.has("glider"));
        assertTrue(travelJson.has("charter"));
        assertTrue(travelJson.has("minigame_tab"));

        // 20. GET /v1/farming-state, /v1/shop, /v1/clue
        HttpResponse<String> farmResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/farming-state"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, farmResp.statusCode());
        JsonObject farmJson = GSON.fromJson(farmResp.body(), JsonObject.class);
        assertEquals(5, farmJson.getAsJsonArray("patches").size());
        assertEquals(4, farmJson.getAsJsonArray("birdhouses").size());

        HttpResponse<String> shopResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/shop"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, shopResp.statusCode());
        JsonObject shopJson = GSON.fromJson(shopResp.body(), JsonObject.class);
        assertFalse(shopJson.get("open").getAsBoolean());
        assertTrue(shopJson.has("items"));
        assertEquals("1", shopJson.get("buy_mode").getAsString());

        HttpResponse<String> clueResp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/clue"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, clueResp.statusCode());
        JsonObject clueJson = GSON.fromJson(clueResp.body(), JsonObject.class);
        assertFalse(clueJson.get("open").getAsBoolean());
        assertEquals("none", clueJson.get("kind").getAsString());
        assertTrue(clueJson.has("puzzle"));
    }

    @Test
    void autoIncrementsPortWhenBasePortIsBusy() throws Exception
    {
        int basePort = findFreePortBlock();
        server = new RpcHttpServer(
            stubProvider(null, null, null, null),
            basePort,
            basePort + 9,
            tempDir.resolve("first.json"),
            20,
            16
        );
        server.start();

        secondaryServer = new RpcHttpServer(
            stubProvider(null, null, null, null),
            server.getPort(),
            server.getPort() + 9,
            tempDir.resolve("second.json"),
            20,
            16
        );
        secondaryServer.start();

        assertEquals(server.getPort() + 1, secondaryServer.getPort());
        assertNotEquals(server.getToken(), secondaryServer.getToken());
    }

    @Test
    void streamsSseEventsWithAuthAndPublishesDiffs() throws Exception
    {
        int basePort = findFreePortBlock();
        server = new RpcHttpServer(
            stubProvider(null, null, null, null),
            basePort,
            basePort + 9,
            tempDir.resolve("sse.json"),
            20,
            16
        );
        server.start();

        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
        String eventsUrl = "http://127.0.0.1:" + server.getPort() + "/v1/events";

        // Unauthenticated SSE -> 401
        HttpResponse<String> noAuthSse = http.send(
            HttpRequest.newBuilder(URI.create(eventsUrl)).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(401, noAuthSse.statusCode());

        // Bad origin SSE -> 403
        HttpResponse<String> badOriginSse = http.send(
            HttpRequest.newBuilder(URI.create(eventsUrl))
                .header("Authorization", "Bearer " + server.getToken())
                .header("Origin", "https://attacker.invalid")
                .GET()
                .build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(403, badOriginSse.statusCode());

        HttpRequest req = HttpRequest.newBuilder(URI.create(eventsUrl))
            .header("Authorization", "Bearer " + server.getToken())
            .GET()
            .build();

        HttpResponse<java.io.InputStream> resp = http.send(req, HttpResponse.BodyHandlers.ofInputStream());
        assertEquals(200, resp.statusCode());
        assertTrue(resp.headers().firstValue("Content-Type").orElse("").startsWith("text/event-stream"));

        try (BufferedReader reader = new BufferedReader(new InputStreamReader(resp.body(), StandardCharsets.UTF_8)))
        {
            assertEquals("event: connected", reader.readLine());
            String dataLine = reader.readLine();
            assertNotNull(dataLine);
            assertTrue(dataLine.startsWith("data: "));
            assertEquals("", reader.readLine());

            JsonObject tickDiff = new JsonObject();
            tickDiff.addProperty("tick", 99);
            tickDiff.addProperty("hp", 50);
            server.publishEvent("tick", tickDiff);

            String idLine = reader.readLine();
            String eventLine = reader.readLine();
            String payloadLine = reader.readLine();
            assertEquals("id: 1", idLine);
            assertEquals("event: tick", eventLine);
            assertTrue(payloadLine.startsWith("data: "));
            JsonObject parsed = GSON.fromJson(payloadLine.substring("data: ".length()), JsonObject.class);
            assertEquals(99, parsed.get("tick").getAsInt());
            assertEquals(50, parsed.get("hp").getAsInt());
            assertEquals(server.getSessionId(), parsed.get("session_id").getAsString());
            assertTrue(parsed.get("ts_ms").getAsLong() > 0L);
            assertTrue(parsed.get("logged_in").getAsBoolean());
        }
    }

    @Test
    void varsEndpointSupportsBatchQueriesDeduplicationAnd256Bound() throws Exception
    {
        int basePort = findFreePortBlock();
        server = new RpcHttpServer(
            stubProvider(null, null, null, null),
            basePort,
            basePort + 9,
            tempDir.resolve("vars.json"),
            20,
            16
        );
        server.start();

        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
        String baseUrl = "http://127.0.0.1:" + server.getPort();
        String auth = "Bearer " + server.getToken();

        // Both varbits and varps
        HttpResponse<String> resp = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/vars?varbits=276,4102,276&varps=172,365"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, resp.statusCode());
        JsonObject body = GSON.fromJson(resp.body(), JsonObject.class);
        assertEquals(RpcHttpServer.SCHEMA_VERSION, body.get("schema").getAsString());
        assertTrue(body.get("ts_ms").getAsLong() > 0L);
        assertEquals(42, body.get("tick").getAsInt());
        assertTrue(body.get("logged_in").getAsBoolean());
        assertEquals("stub-session-uuid", body.get("session_id").getAsString());
        assertEquals(276 % 11, body.getAsJsonObject("varbits").get("276").getAsInt());
        assertEquals(4102 % 11, body.getAsJsonObject("varbits").get("4102").getAsInt());
        assertEquals(2, body.getAsJsonObject("varbits").size());
        assertEquals(172 % 13, body.getAsJsonObject("varps").get("172").getAsInt());
        assertEquals(365 % 13, body.getAsJsonObject("varps").get("365").getAsInt());
        assertEquals(2, body.getAsJsonObject("varps").size());

        // Single-sided queries: varbits-only and varps-only
        HttpResponse<String> vbOnly = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/vars?varbits=0,276"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, vbOnly.statusCode());
        JsonObject vbOnlyJson = GSON.fromJson(vbOnly.body(), JsonObject.class);
        assertEquals(2, vbOnlyJson.getAsJsonObject("varbits").size());
        assertEquals(0, vbOnlyJson.getAsJsonObject("varps").size());

        HttpResponse<String> vpOnly = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/vars?varps=365"))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, vpOnly.statusCode());
        JsonObject vpOnlyJson = GSON.fromJson(vpOnly.body(), JsonObject.class);
        assertEquals(0, vpOnlyJson.getAsJsonObject("varbits").size());
        assertEquals(1, vpOnlyJson.getAsJsonObject("varps").size());

        // Boundary: exactly 256 combined IDs (200 varbits + 56 varps) -> 200
        StringBuilder vb200 = new StringBuilder();
        for (int i = 0; i < 200; i++)
        {
            if (i > 0) vb200.append(',');
            vb200.append(i);
        }
        StringBuilder vp56 = new StringBuilder();
        for (int i = 0; i < 56; i++)
        {
            if (i > 0) vp56.append(',');
            vp56.append(i);
        }
        HttpResponse<String> maxOk = http.send(
            HttpRequest.newBuilder(URI.create(baseUrl + "/v1/vars?varbits=" + vb200 + "&varps=" + vp56))
                .header("Authorization", auth).GET().build(),
            HttpResponse.BodyHandlers.ofString()
        );
        assertEquals(200, maxOk.statusCode());
        JsonObject maxOkJson = GSON.fromJson(maxOk.body(), JsonObject.class);
        assertEquals(200, maxOkJson.getAsJsonObject("varbits").size());
        assertEquals(56, maxOkJson.getAsJsonObject("varps").size());

        // Invalid queries -> 400
        for (String badQuery : new String[]{
            "/v1/vars",
            "/v1/vars?varbits=&varps=",
            "/v1/vars?varbits=-1",
            "/v1/vars?varps=abc",
            "/v1/vars?varbits=276,,4102",
            "/v1/vars?varbits=276,",
            "/v1/vars?varbits=" + vb200 + "&varps=" + vp56 + ",999"
        })
        {
            assertEquals(400, http.send(
                HttpRequest.newBuilder(URI.create(baseUrl + badQuery))
                    .header("Authorization", auth).GET().build(),
                HttpResponse.BodyHandlers.ofString()).statusCode(), "Expected 400 for " + badQuery);
        }
    }

    @Test
    void sseTickEventsGuaranteeSessionIdLoggedInTsMsAndMonotonicTick() throws Exception
    {
        int basePort = findFreePortBlock();
        server = new RpcHttpServer(
            stubProvider(null, null, null, null),
            basePort,
            basePort + 9,
            tempDir.resolve("sse-tick.json"),
            20,
            16
        );
        server.start();

        String initialSession = server.getSessionId();
        assertNotNull(UUID.fromString(initialSession));

        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
        HttpRequest req = HttpRequest.newBuilder(
            URI.create("http://127.0.0.1:" + server.getPort() + "/v1/events"))
            .header("Authorization", "Bearer " + server.getToken())
            .GET()
            .build();
        HttpResponse<java.io.InputStream> resp = http.send(req, HttpResponse.BodyHandlers.ofInputStream());
        assertEquals(200, resp.statusCode());

        try (BufferedReader reader = new BufferedReader(new InputStreamReader(resp.body(), StandardCharsets.UTF_8)))
        {
            assertEquals("event: connected", reader.readLine());
            String connLine = reader.readLine();
            JsonObject connJson = GSON.fromJson(connLine.substring("data: ".length()), JsonObject.class);
            assertEquals(initialSession, connJson.get("session_id").getAsString());
            assertEquals("", reader.readLine());

            // Publish ticks 50, 50 (duplicate), 40 (regressed) -> must emit 50, 51, 52
            for (int[] pair : new int[][]{{50, 50}, {50, 51}, {40, 52}})
            {
                JsonObject tickPayload = new JsonObject();
                tickPayload.addProperty("tick", pair[0]);
                server.publishEvent("tick", tickPayload);

                assertTrue(reader.readLine().startsWith("id: "));
                assertEquals("event: tick", reader.readLine());
                String dataLine = reader.readLine();
                assertEquals("", reader.readLine());

                JsonObject parsed = GSON.fromJson(dataLine.substring("data: ".length()), JsonObject.class);
                assertEquals(initialSession, parsed.get("session_id").getAsString());
                assertEquals(pair[1], parsed.get("tick").getAsInt());
                assertTrue(parsed.get("ts_ms").getAsLong() > 0L);
                assertTrue(parsed.get("logged_in").getAsBoolean());
            }

            // Rotating session_id resets monotonic counter cleanly
            String nextSession = UUID.randomUUID().toString();
            server.setSessionId(nextSession);
            JsonObject newSessTick = new JsonObject();
            newSessTick.addProperty("tick", 1);
            newSessTick.addProperty("logged_in", true);
            server.publishEvent("tick", newSessTick);

            assertTrue(reader.readLine().startsWith("id: "));
            assertEquals("event: tick", reader.readLine());
            String nextLine = reader.readLine();
            assertEquals("", reader.readLine());
            JsonObject parsedNext = GSON.fromJson(nextLine.substring("data: ".length()), JsonObject.class);
            assertEquals(nextSession, parsedNext.get("session_id").getAsString());
            assertEquals(1, parsedNext.get("tick").getAsInt());
            assertTrue(parsedNext.get("ts_ms").getAsLong() > 0L);
            assertTrue(parsedNext.get("logged_in").getAsBoolean());
        }
    }
}
