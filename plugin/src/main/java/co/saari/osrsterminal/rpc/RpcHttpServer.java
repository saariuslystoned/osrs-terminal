package co.saari.osrsterminal.rpc;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.OutputStream;
import java.net.BindException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.FileSystems;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.PosixFilePermission;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Collections;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Strictly read-only localhost HTTP + SSE state server backed by JDK {@link HttpServer}.
 *
 * <p>Security invariants:
 * <ul>
 *   <li>Binds strictly to {@code 127.0.0.1} (default port range {@code 37800..37809}).</li>
 *   <li>Generates a fresh 32-byte random hex bearer token on startup and writes it to
 *       {@code ~/.runelite/osrs-terminal-rpc.json} with POSIX mode {@code 0600}.</li>
 *   <li>Requires {@code Authorization: Bearer <token>} (constant-time comparison) on every {@code /v1/*} route.</li>
 *   <li>Rejects any request carrying a non-localhost {@code Origin} header with HTTP {@code 403}.</li>
 *   <li>Accepts {@code GET} only; performs zero game mutations or input injection.</li>
 * </ul>
 */
public final class RpcHttpServer
{
    public static final String SCHEMA_VERSION = "osrs-terminal.rpc.v1";
    public static final int DEFAULT_BASE_PORT = 37800;
    public static final int DEFAULT_PORT_SPAN = 10; // 37800..37809 inclusive
    public static final int MAX_ENTITY_RADIUS = 48;
    public static final int DEFAULT_ENTITY_LIMIT = 64;
    public static final int MAX_ENTITY_LIMIT = 256;
    public static final int MAX_COLLISION_RADIUS = 52;
    public static final int MAX_VARBIT_IDS = 64;
    public static final int MAX_VARS_PER_QUERY = 256;
    public static final int MAX_PROJECT_TILES = 32;
    public static final int DEFAULT_VARBIT_DIFF_LIMIT = 50;
    public static final int MAX_VARBIT_DIFF_LIMIT = 200;

    private static final Logger LOG = LoggerFactory.getLogger(RpcHttpServer.class);
    private static final Gson GSON = new Gson();
    private static final int MAX_SSE_CLIENTS = 16;
    private static final int SSE_QUEUE_CAPACITY = 256;
    private static final long SSE_KEEPALIVE_SECONDS = 15L;
    private static final String SSE_CLOSE_SENTINEL = "\u0000CLOSE";
    private static final Set<PosixFilePermission> MODE_0600 = EnumSet.of(
        PosixFilePermission.OWNER_READ,
        PosixFilePermission.OWNER_WRITE
    );

    /**
     * Parsed query parameters for {@code GET /v1/entities}.
     */
    public static final class EntityQuery
    {
        private final int radius;
        private final boolean actionable;
        private final String nameFilter;
        private final int[] tileFilter;
        private final int limit;

        public EntityQuery(int radius, boolean actionable, String nameFilter, int[] tileFilter, int limit)
        {
            this.radius = clamp(radius, 1, MAX_ENTITY_RADIUS);
            this.actionable = actionable;
            this.nameFilter = (nameFilter != null && !nameFilter.isEmpty()) ? nameFilter : null;
            this.tileFilter = (tileFilter != null && tileFilter.length == 3)
                ? new int[]{tileFilter[0], tileFilter[1], tileFilter[2]}
                : null;
            this.limit = clamp(limit, 1, MAX_ENTITY_LIMIT);
        }

        public int getRadius()
        {
            return radius;
        }

        public boolean isActionable()
        {
            return actionable;
        }

        public String getNameFilter()
        {
            return nameFilter;
        }

        public int[] getTileFilter()
        {
            return tileFilter != null ? new int[]{tileFilter[0], tileFilter[1], tileFilter[2]} : null;
        }

        public int getLimit()
        {
            return limit;
        }
    }

    /**
     * Parsed tile specification for {@code GET /v1/project}. Null {@code plane} defaults to local player plane.
     */
    public static final class TileSpec
    {
        private final int x;
        private final int y;
        private final Integer plane;

        public TileSpec(int x, int y, Integer plane)
        {
            this.x = x;
            this.y = y;
            this.plane = plane;
        }

        public int getX()
        {
            return x;
        }

        public int getY()
        {
            return y;
        }

        public Integer getPlane()
        {
            return plane;
        }
    }

    /**
     * Parsed query parameters for {@code GET /v1/vars}.
     */
    public static final class VarsQuery
    {
        private final List<Integer> varbits;
        private final List<Integer> varps;

        public VarsQuery(List<Integer> varbits, List<Integer> varps)
        {
            this.varbits = varbits == null
                ? Collections.emptyList()
                : Collections.unmodifiableList(new ArrayList<>(varbits));
            this.varps = varps == null
                ? Collections.emptyList()
                : Collections.unmodifiableList(new ArrayList<>(varps));
        }

        public List<Integer> getVarbits()
        {
            return varbits;
        }

        public List<Integer> getVarps()
        {
            return varps;
        }

        public int totalCount()
        {
            return varbits.size() + varps.size();
        }
    }

    /**
     * Read-only state provider invoked by HTTP handlers (marshaled onto ClientThread by the plugin).
     */
    public interface StateProvider
    {
        JsonObject health() throws Exception;

        JsonObject snapshot() throws Exception;

        JsonObject entities(EntityQuery query) throws Exception;

        JsonObject collision(int radius) throws Exception;

        JsonObject player() throws Exception;

        JsonObject dialogue() throws Exception;

        JsonObject menu() throws Exception;

        JsonObject varbits(int[] ids) throws Exception;

        JsonObject vars(List<Integer> varbits, List<Integer> varps) throws Exception;

        JsonObject project(List<TileSpec> tiles) throws Exception;

        JsonObject inventory() throws Exception;

        JsonObject ge() throws Exception;

        JsonObject bank(String nameFilter) throws Exception;

        JsonObject makex() throws Exception;

        JsonObject varbitDiffs(int sinceTick, int limit) throws Exception;

        JsonObject spells() throws Exception;

        JsonObject prayer() throws Exception;

        JsonObject equipment() throws Exception;

        JsonObject poh() throws Exception;

        JsonObject uiModals(Integer worldFilter) throws Exception;

        JsonObject travelUi() throws Exception;

        JsonObject farmingState() throws Exception;

        JsonObject shop() throws Exception;

        JsonObject clue() throws Exception;

        JsonObject quests(String nameFilter, String stateFilter) throws Exception;

        JsonObject combat() throws Exception;
    }

    private final StateProvider stateProvider;
    private final int basePort;
    private final int maxPort;
    private final Path tokenFilePath;
    private final int defaultEntityRadius;
    private final int defaultCollisionRadius;

    private final AtomicBoolean running = new AtomicBoolean(false);
    private final AtomicLong eventSeq = new AtomicLong(0L);
    private final CopyOnWriteArrayList<SseSubscriber> subscribers = new CopyOnWriteArrayList<>();
    private final Object tickSeqLock = new Object();

    private volatile HttpServer server;
    private volatile ExecutorService executor;
    private volatile int boundPort = -1;
    private volatile String bearerToken;
    private volatile byte[] bearerTokenBytes;
    private volatile long startedAtMs;
    private volatile long pid;
    private volatile String sessionId = UUID.randomUUID().toString();
    private String lastTickSessionId = null;
    private int lastPublishedTick = -1;

    public RpcHttpServer(StateProvider stateProvider)
    {
        this(
            stateProvider,
            DEFAULT_BASE_PORT,
            DEFAULT_BASE_PORT + DEFAULT_PORT_SPAN - 1,
            defaultTokenFilePath(),
            20,
            16
        );
    }

    public RpcHttpServer(
        StateProvider stateProvider,
        int basePort,
        int maxPort,
        Path tokenFilePath,
        int defaultEntityRadius,
        int defaultCollisionRadius)
    {
        if (stateProvider == null)
        {
            throw new IllegalArgumentException("stateProvider must not be null");
        }
        if (basePort < 1 || maxPort > 65535 || basePort > maxPort)
        {
            throw new IllegalArgumentException("Invalid port range: " + basePort + ".." + maxPort);
        }
        this.stateProvider = stateProvider;
        this.basePort = basePort;
        this.maxPort = maxPort;
        this.tokenFilePath = tokenFilePath != null ? tokenFilePath : defaultTokenFilePath();
        this.defaultEntityRadius = clamp(defaultEntityRadius, 1, MAX_ENTITY_RADIUS);
        this.defaultCollisionRadius = clamp(defaultCollisionRadius, 1, MAX_COLLISION_RADIUS);
    }

    public static Path defaultTokenFilePath()
    {
        return Paths.get(System.getProperty("user.home"), ".runelite", "osrs-terminal-rpc.json");
    }

    public synchronized void start() throws IOException
    {
        if (running.get())
        {
            return;
        }

        InetAddress loopback = InetAddress.getByName("127.0.0.1");
        HttpServer bound = null;
        int chosenPort = -1;
        IOException lastBindError = null;

        for (int port = basePort; port <= maxPort; port++)
        {
            try
            {
                bound = HttpServer.create(new InetSocketAddress(loopback, port), 32);
                chosenPort = bound.getAddress().getPort();
                break;
            }
            catch (BindException ex)
            {
                lastBindError = ex;
            }
        }

        if (bound == null)
        {
            throw new IOException(
                "Unable to bind localhost RPC server on 127.0.0.1:" + basePort + ".." + maxPort,
                lastBindError
            );
        }

        String token = generateBearerToken();
        long now = System.currentTimeMillis();
        long currentPid = ProcessHandle.current().pid();

        AtomicInteger threadNum = new AtomicInteger(1);
        ExecutorService pool = Executors.newCachedThreadPool(r -> {
            Thread t = new Thread(r, "osrs-terminal-rpc-" + threadNum.getAndIncrement());
            t.setDaemon(true);
            return t;
        });

        this.bearerToken = token;
        this.bearerTokenBytes = token.getBytes(StandardCharsets.UTF_8);
        this.boundPort = chosenPort;
        this.startedAtMs = now;
        this.pid = currentPid;
        this.executor = pool;
        this.server = bound;
        synchronized (tickSeqLock)
        {
            this.lastTickSessionId = null;
            this.lastPublishedTick = -1;
        }

        bound.setExecutor(pool);
        bound.createContext("/v1/", this::handleV1);
        bound.createContext("/", this::handleRootFallback);

        try
        {
            writeTokenFile(this.tokenFilePath, chosenPort, token, currentPid, now);
            running.set(true);
            bound.start();
            LOG.info("OSRS Terminal RPC server listening on http://127.0.0.1:{} (token file: {})",
                chosenPort, this.tokenFilePath);
        }
        catch (IOException ex)
        {
            running.set(false);
            bound.stop(0);
            pool.shutdownNow();
            this.server = null;
            this.executor = null;
            this.boundPort = -1;
            throw ex;
        }
    }

    public synchronized void stop()
    {
        if (!running.compareAndSet(true, false))
        {
            return;
        }

        for (SseSubscriber sub : subscribers)
        {
            sub.close();
        }
        subscribers.clear();

        HttpServer current = this.server;
        this.server = null;
        if (current != null)
        {
            current.stop(0);
        }

        ExecutorService pool = this.executor;
        this.executor = null;
        if (pool != null)
        {
            pool.shutdownNow();
        }

        cleanupTokenFileIfOwned();
        LOG.info("OSRS Terminal RPC server stopped (was port {})", boundPort);
        this.boundPort = -1;
    }

    public boolean isRunning()
    {
        return running.get();
    }

    public int getPort()
    {
        return boundPort;
    }

    public String getToken()
    {
        return bearerToken;
    }

    public Path getTokenFilePath()
    {
        return tokenFilePath;
    }

    public int getSubscriberCount()
    {
        return subscribers.size();
    }

    public String getSessionId()
    {
        return sessionId;
    }

    public void setSessionId(String sessionId)
    {
        if (sessionId != null && !sessionId.trim().isEmpty())
        {
            this.sessionId = sessionId.trim();
        }
    }

    /**
     * Publishes a non-blocking SSE event to all connected {@code /v1/events} clients.
     */
    public void publishEvent(String eventType, JsonObject payload)
    {
        if (!running.get() || subscribers.isEmpty() || eventType == null || payload == null)
        {
            return;
        }
        JsonObject out = "tick".equals(eventType) ? normalizeTickEvent(payload) : payload;
        long id = eventSeq.incrementAndGet();
        String safeType = eventType.replaceAll("[^a-zA-Z0-9._-]", "_");
        String frame = "id: " + id + "\nevent: " + safeType + "\ndata: " + out.toString() + "\n\n";
        for (SseSubscriber sub : subscribers)
        {
            sub.offer(frame);
        }
    }

    private JsonObject normalizeTickEvent(JsonObject payload)
    {
        JsonObject out = payload.deepCopy();
        if (!out.has("schema") || out.get("schema").isJsonNull())
        {
            out.addProperty("schema", SCHEMA_VERSION);
        }
        String resolvedSessionId;
        if (out.has("session_id") && !out.get("session_id").isJsonNull()
            && !out.get("session_id").getAsString().trim().isEmpty())
        {
            resolvedSessionId = out.get("session_id").getAsString().trim();
        }
        else
        {
            resolvedSessionId = this.sessionId;
            out.addProperty("session_id", resolvedSessionId);
        }
        if (!out.has("ts_ms") || out.get("ts_ms").isJsonNull())
        {
            out.addProperty("ts_ms", System.currentTimeMillis());
        }
        if (!out.has("logged_in") || out.get("logged_in").isJsonNull())
        {
            out.addProperty("logged_in", true);
        }
        int rawTick = (out.has("tick") && !out.get("tick").isJsonNull()) ? out.get("tick").getAsInt() : 0;
        int monotonicTick;
        synchronized (tickSeqLock)
        {
            if (!resolvedSessionId.equals(lastTickSessionId))
            {
                lastTickSessionId = resolvedSessionId;
                lastPublishedTick = rawTick;
                monotonicTick = rawTick;
            }
            else
            {
                monotonicTick = (rawTick > lastPublishedTick) ? rawTick : (lastPublishedTick + 1);
                lastPublishedTick = monotonicTick;
            }
        }
        out.addProperty("tick", monotonicTick);
        return out;
    }

    private void handleRootFallback(HttpExchange exchange) throws IOException
    {
        try
        {
            if (!enforceOrigin(exchange))
            {
                return;
            }
            if (!enforceAuth(exchange))
            {
                return;
            }
            sendJsonError(exchange, 404, "not_found");
        }
        finally
        {
            exchange.close();
        }
    }

    private void handleV1(HttpExchange exchange) throws IOException
    {
        boolean keepOpenForSse = false;
        try
        {
            if (!enforceOrigin(exchange))
            {
                return;
            }
            if (!enforceAuth(exchange))
            {
                return;
            }
            if (!"GET".equalsIgnoreCase(exchange.getRequestMethod()))
            {
                exchange.getResponseHeaders().set("Allow", "GET");
                sendJsonError(exchange, 405, "method_not_allowed");
                return;
            }

            String path = exchange.getRequestURI().getPath();
            String rawQuery = exchange.getRequestURI().getRawQuery();
            if ("/v1/health".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::health);
            }
            else if ("/v1/snapshot".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::snapshot);
            }
            else if ("/v1/player".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::player);
            }
            else if ("/v1/dialogue".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::dialogue);
            }
            else if ("/v1/menu".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::menu);
            }
            else if ("/v1/varbits".equals(path))
            {
                int[] ids = parseVarbitIds(rawQuery);
                if (ids == null)
                {
                    sendJsonError(exchange, 400, "invalid_varbit_ids");
                    return;
                }
                handleJsonEndpoint(exchange, () -> stateProvider.varbits(ids));
            }
            else if ("/v1/vars".equals(path))
            {
                VarsQuery varsQuery = parseVarsQuery(rawQuery);
                if (varsQuery == null)
                {
                    sendJsonError(exchange, 400, "invalid_vars_query");
                    return;
                }
                handleJsonEndpoint(exchange, () -> stateProvider.vars(varsQuery.getVarbits(), varsQuery.getVarps()));
            }
            else if ("/v1/project".equals(path))
            {
                List<TileSpec> tiles = parseProjectTiles(rawQuery);
                if (tiles == null)
                {
                    sendJsonError(exchange, 400, "invalid_tiles");
                    return;
                }
                handleJsonEndpoint(exchange, () -> stateProvider.project(tiles));
            }
            else if ("/v1/inventory".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::inventory);
            }
            else if ("/v1/ge".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::ge);
            }
            else if ("/v1/bank".equals(path))
            {
                Map<String, String> params = parseQueryParams(rawQuery);
                String rawName = params.get("name");
                String nameFilter = (rawName != null && !rawName.trim().isEmpty()) ? rawName.trim() : null;
                handleJsonEndpoint(exchange, () -> stateProvider.bank(nameFilter));
            }
            else if ("/v1/makex".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::makex);
            }
            else if ("/v1/varbit-diffs".equals(path))
            {
                Integer sinceTick = parseOptionalNonNegativeIntParam(rawQuery, "since_tick", 0, Integer.MAX_VALUE);
                Integer limit = parseOptionalIntParam(rawQuery, "limit", DEFAULT_VARBIT_DIFF_LIMIT, 1, MAX_VARBIT_DIFF_LIMIT);
                if (sinceTick == null || limit == null)
                {
                    sendJsonError(exchange, 400, "invalid_varbit_diff_query");
                    return;
                }
                final int resolvedSince = sinceTick;
                final int resolvedLimit = limit;
                handleJsonEndpoint(exchange, () -> stateProvider.varbitDiffs(resolvedSince, resolvedLimit));
            }
            else if ("/v1/spells".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::spells);
            }
            else if ("/v1/prayer".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::prayer);
            }
            else if ("/v1/equipment".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::equipment);
            }
            else if ("/v1/poh".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::poh);
            }
            else if ("/v1/quests".equals(path))
            {
                Map<String, String> params = parseQueryParams(rawQuery);
                String rawName = params.get("name");
                String nameFilter = (rawName != null && !rawName.trim().isEmpty()) ? rawName.trim() : null;
                String rawState = params.get("state");
                String stateFilter = (rawState != null && !rawState.trim().isEmpty()) ? rawState.trim() : null;
                if (stateFilter != null)
                {
                    String upper = stateFilter.toUpperCase(java.util.Locale.ROOT);
                    if (!"NOT_STARTED".equals(upper) && !"IN_PROGRESS".equals(upper) && !"FINISHED".equals(upper))
                    {
                        sendJsonError(exchange, 400, "invalid_quest_state");
                        return;
                    }
                    stateFilter = upper;
                }
                final String resolvedName = nameFilter;
                final String resolvedState = stateFilter;
                handleJsonEndpoint(exchange, () -> stateProvider.quests(resolvedName, resolvedState));
            }
            else if ("/v1/combat".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::combat);
            }
            else if ("/v1/ui-modals".equals(path) || "/v1/modals".equals(path))
            {
                Map<String, String> params = parseQueryParams(rawQuery);
                Integer worldFilter = null;
                if (params.containsKey("world"))
                {
                    worldFilter = parsePositiveInt(params.get("world"), 1, 9999);
                    if (worldFilter == null)
                    {
                        sendJsonError(exchange, 400, "invalid_world");
                        return;
                    }
                }
                final Integer resolvedWorld = worldFilter;
                handleJsonEndpoint(exchange, () -> stateProvider.uiModals(resolvedWorld));
            }
            else if ("/v1/travel-ui".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::travelUi);
            }
            else if ("/v1/farming-state".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::farmingState);
            }
            else if ("/v1/shop".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::shop);
            }
            else if ("/v1/clue".equals(path))
            {
                handleJsonEndpoint(exchange, stateProvider::clue);
            }
            else if ("/v1/entities".equals(path))
            {
                EntityQuery query = parseEntityQuery(rawQuery, defaultEntityRadius);
                if (query == null)
                {
                    sendJsonError(exchange, 400, "invalid_entity_query");
                    return;
                }
                handleJsonEndpoint(exchange, () -> stateProvider.entities(query));
            }
            else if ("/v1/collision".equals(path))
            {
                Integer radius = parseOptionalIntParam(
                    rawQuery,
                    "radius",
                    defaultCollisionRadius,
                    1,
                    MAX_COLLISION_RADIUS
                );
                if (radius == null)
                {
                    sendJsonError(exchange, 400, "invalid_radius");
                    return;
                }
                final int resolvedRadius = radius;
                handleJsonEndpoint(exchange, () -> stateProvider.collision(resolvedRadius));
            }
            else if ("/v1/events".equals(path))
            {
                keepOpenForSse = true;
                handleSseStream(exchange);
            }
            else
            {
                sendJsonError(exchange, 404, "not_found");
            }
        }
        finally
        {
            if (!keepOpenForSse)
            {
                exchange.close();
            }
        }
    }

    @FunctionalInterface
    private interface JsonSupplier
    {
        JsonObject get() throws Exception;
    }

    private void handleJsonEndpoint(HttpExchange exchange, JsonSupplier supplier) throws IOException
    {
        try
        {
            JsonObject body = supplier.get();
            if (body == null)
            {
                sendJsonError(exchange, 503, "state_unavailable");
                return;
            }
            sendJson(exchange, 200, body);
        }
        catch (TimeoutException ex)
        {
            sendJsonError(exchange, 503, "client_thread_timeout");
        }
        catch (InterruptedException ex)
        {
            Thread.currentThread().interrupt();
            sendJsonError(exchange, 503, "interrupted");
        }
        catch (Exception ex)
        {
            LOG.warn("RPC handler failed for {}: {}", exchange.getRequestURI().getPath(), ex.getMessage());
            sendJsonError(exchange, 500, "internal_error");
        }
    }

    private void handleSseStream(HttpExchange exchange) throws IOException
    {
        if (subscribers.size() >= MAX_SSE_CLIENTS)
        {
            try
            {
                sendJsonError(exchange, 503, "too_many_sse_clients");
            }
            finally
            {
                exchange.close();
            }
            return;
        }

        Headers resp = exchange.getResponseHeaders();
        resp.set("Content-Type", "text/event-stream; charset=utf-8");
        resp.set("Cache-Control", "no-cache, no-store");
        resp.set("Connection", "keep-alive");
        resp.set("X-Accel-Buffering", "no");
        resp.set("X-Content-Type-Options", "nosniff");

        SseSubscriber subscriber = new SseSubscriber();
        subscribers.add(subscriber);
        try
        {
            exchange.sendResponseHeaders(200, 0L);
            OutputStream out = exchange.getResponseBody();

            JsonObject hello = new JsonObject();
            hello.addProperty("schema", SCHEMA_VERSION);
            hello.addProperty("session_id", this.sessionId);
            hello.addProperty("ts_ms", System.currentTimeMillis());
            String initial = "event: connected\ndata: " + hello.toString() + "\n\n";
            out.write(initial.getBytes(StandardCharsets.UTF_8));
            out.flush();

            while (running.get() && !subscriber.closed)
            {
                String next = subscriber.queue.poll(SSE_KEEPALIVE_SECONDS, TimeUnit.SECONDS);
                if (!running.get() || subscriber.closed || SSE_CLOSE_SENTINEL.equals(next))
                {
                    break;
                }
                if (next == null)
                {
                    out.write(": keepalive\n\n".getBytes(StandardCharsets.UTF_8));
                    out.flush();
                }
                else
                {
                    out.write(next.getBytes(StandardCharsets.UTF_8));
                    out.flush();
                }
            }
        }
        catch (IOException ex)
        {
            // Normal client disconnect.
        }
        catch (InterruptedException ex)
        {
            Thread.currentThread().interrupt();
        }
        finally
        {
            subscriber.close();
            subscribers.remove(subscriber);
            exchange.close();
        }
    }

    private boolean enforceOrigin(HttpExchange exchange) throws IOException
    {
        List<String> origins = exchange.getRequestHeaders().get("Origin");
        if (origins == null || origins.isEmpty())
        {
            return true;
        }
        if (origins.size() > 1)
        {
            sendJsonError(exchange, 403, "forbidden_origin");
            return false;
        }
        if (!isAllowedOrigin(origins.get(0)))
        {
            sendJsonError(exchange, 403, "forbidden_origin");
            return false;
        }
        return true;
    }

    private boolean enforceAuth(HttpExchange exchange) throws IOException
    {
        List<String> authHeaders = exchange.getRequestHeaders().get("Authorization");
        if (authHeaders == null || authHeaders.size() != 1)
        {
            exchange.getResponseHeaders().set("WWW-Authenticate", "Bearer");
            sendJsonError(exchange, 401, "unauthorized");
            return false;
        }
        String header = authHeaders.get(0);
        if (!isAuthorizedHeader(header, this.bearerTokenBytes))
        {
            exchange.getResponseHeaders().set("WWW-Authenticate", "Bearer");
            sendJsonError(exchange, 401, "unauthorized");
            return false;
        }
        return true;
    }

    /**
     * Validates an HTTP {@code Origin} header value, permitting only exact localhost origins
     * ({@code http/https} with host {@code localhost}, {@code 127.0.0.1}, or {@code [::1]}).
     */
    public static boolean isAllowedOrigin(String origin)
    {
        if (origin == null)
        {
            return true;
        }
        String trimmed = origin.trim();
        if (trimmed.isEmpty())
        {
            return false;
        }
        if ("null".equalsIgnoreCase(trimmed))
        {
            return false;
        }
        URI uri;
        try
        {
            uri = new URI(trimmed);
        }
        catch (URISyntaxException ex)
        {
            return false;
        }

        String scheme = uri.getScheme();
        if (scheme == null)
        {
            return false;
        }
        String lowerScheme = scheme.toLowerCase(Locale.ROOT);
        if (!"http".equals(lowerScheme) && !"https".equals(lowerScheme))
        {
            return false;
        }
        if (uri.getRawUserInfo() != null
            || uri.getRawQuery() != null
            || uri.getRawFragment() != null)
        {
            return false;
        }
        String rawPath = uri.getRawPath();
        if (rawPath != null && !rawPath.isEmpty())
        {
            return false;
        }
        String host = uri.getHost();
        if (host == null)
        {
            return false;
        }
        String lowerHost = host.toLowerCase(Locale.ROOT);
        return "localhost".equals(lowerHost)
            || "127.0.0.1".equals(lowerHost)
            || "[::1]".equals(lowerHost)
            || "::1".equals(lowerHost);
    }

    static boolean isAuthorizedHeader(String authHeader, byte[] expectedTokenBytes)
    {
        if (authHeader == null || expectedTokenBytes == null || expectedTokenBytes.length == 0)
        {
            return false;
        }
        if (!authHeader.startsWith("Bearer "))
        {
            return false;
        }
        String provided = authHeader.substring("Bearer ".length());
        if (provided.isEmpty())
        {
            return false;
        }
        byte[] providedBytes = provided.getBytes(StandardCharsets.UTF_8);
        return MessageDigest.isEqual(expectedTokenBytes, providedBytes);
    }

    static Map<String, String> parseQueryParams(String rawQuery)
    {
        Map<String, String> params = new HashMap<>();
        if (rawQuery == null || rawQuery.isEmpty())
        {
            return params;
        }
        for (String pair : rawQuery.split("&"))
        {
            if (pair.isEmpty())
            {
                continue;
            }
            int eq = pair.indexOf('=');
            String rawKey = eq >= 0 ? pair.substring(0, eq) : pair;
            String rawVal = eq >= 0 ? pair.substring(eq + 1) : "";
            String key = URLDecoder.decode(rawKey, StandardCharsets.UTF_8);
            String val = URLDecoder.decode(rawVal, StandardCharsets.UTF_8);
            params.put(key, val);
        }
        return params;
    }

    static EntityQuery parseEntityQuery(String rawQuery, int defaultRadius)
    {
        Map<String, String> params = parseQueryParams(rawQuery);

        int radius = defaultRadius;
        if (params.containsKey("radius"))
        {
            Integer parsed = parsePositiveInt(params.get("radius"), 1, MAX_ENTITY_RADIUS);
            if (parsed == null)
            {
                return null;
            }
            radius = parsed;
        }

        boolean actionable = true;
        if (params.containsKey("actionable"))
        {
            Boolean parsed = parseBooleanParam(params.get("actionable"));
            if (parsed == null)
            {
                return null;
            }
            actionable = parsed;
        }

        String name = null;
        if (params.containsKey("name"))
        {
            String rawName = params.get("name").trim();
            if (!rawName.isEmpty())
            {
                name = rawName;
            }
        }

        int[] tile = null;
        if (params.containsKey("tile"))
        {
            tile = parseTileParam(params.get("tile"));
            if (tile == null)
            {
                return null;
            }
        }

        int limit = DEFAULT_ENTITY_LIMIT;
        if (params.containsKey("limit"))
        {
            Integer parsed = parsePositiveInt(params.get("limit"), 1, MAX_ENTITY_LIMIT);
            if (parsed == null)
            {
                return null;
            }
            limit = parsed;
        }

        return new EntityQuery(radius, actionable, name, tile, limit);
    }

    static int[] parseVarbitIds(String rawQuery)
    {
        Map<String, String> params = parseQueryParams(rawQuery);
        String raw = params.get("ids");
        if (raw == null || raw.trim().isEmpty())
        {
            return null;
        }
        String[] parts = raw.split(",");
        if (parts.length == 0 || parts.length > MAX_VARBIT_IDS)
        {
            return null;
        }
        int[] ids = new int[parts.length];
        for (int i = 0; i < parts.length; i++)
        {
            String part = parts[i].trim();
            if (part.isEmpty())
            {
                return null;
            }
            try
            {
                int val = Integer.parseInt(part);
                if (val < 0)
                {
                    return null;
                }
                ids[i] = val;
            }
            catch (NumberFormatException ex)
            {
                return null;
            }
        }
        return ids;
    }

    static VarsQuery parseVarsQuery(String rawQuery)
    {
        Map<String, String> params = parseQueryParams(rawQuery);
        String rawVarbits = params.get("varbits");
        String rawVarps = params.get("varps");

        List<Integer> varbits = parseBoundedIdList(rawVarbits, MAX_VARS_PER_QUERY);
        if (varbits == null)
        {
            return null;
        }
        List<Integer> varps = parseBoundedIdList(rawVarps, MAX_VARS_PER_QUERY);
        if (varps == null)
        {
            return null;
        }

        int rawVarbitCount = countRawParts(rawVarbits);
        int rawVarpCount = countRawParts(rawVarps);
        if (rawVarbitCount + rawVarpCount == 0 || rawVarbitCount + rawVarpCount > MAX_VARS_PER_QUERY)
        {
            return null;
        }
        if (varbits.isEmpty() && varps.isEmpty())
        {
            return null;
        }
        if (varbits.size() + varps.size() > MAX_VARS_PER_QUERY)
        {
            return null;
        }
        return new VarsQuery(varbits, varps);
    }

    private static int countRawParts(String raw)
    {
        if (raw == null || raw.trim().isEmpty())
        {
            return 0;
        }
        return raw.split(",", -1).length;
    }

    private static List<Integer> parseBoundedIdList(String raw, int maxIds)
    {
        if (raw == null || raw.trim().isEmpty())
        {
            return Collections.emptyList();
        }
        String[] parts = raw.split(",", -1);
        if (parts.length == 0 || parts.length > maxIds)
        {
            return null;
        }
        LinkedHashSet<Integer> unique = new LinkedHashSet<>(parts.length);
        for (String rawPart : parts)
        {
            String part = rawPart.trim();
            if (part.isEmpty())
            {
                return null;
            }
            try
            {
                int val = Integer.parseInt(part);
                if (val < 0)
                {
                    return null;
                }
                unique.add(val);
            }
            catch (NumberFormatException ex)
            {
                return null;
            }
        }
        return new ArrayList<>(unique);
    }

    static List<TileSpec> parseProjectTiles(String rawQuery)
    {
        Map<String, String> params = parseQueryParams(rawQuery);
        String raw = params.get("tiles");
        if (raw == null || raw.trim().isEmpty())
        {
            return null;
        }
        String[] entries = raw.split("[;|]", -1);
        if (entries.length == 0 || entries.length > MAX_PROJECT_TILES)
        {
            return null;
        }
        List<TileSpec> out = new ArrayList<>(entries.length);
        for (String entry : entries)
        {
            String trimmed = entry.trim();
            if (trimmed.isEmpty())
            {
                return null;
            }
            String[] coords = trimmed.split(",", -1);
            if (coords.length != 2 && coords.length != 3)
            {
                return null;
            }
            try
            {
                int x = Integer.parseInt(coords[0].trim());
                int y = Integer.parseInt(coords[1].trim());
                Integer plane = null;
                if (coords.length == 3)
                {
                    int p = Integer.parseInt(coords[2].trim());
                    if (p < 0 || p > 3)
                    {
                        return null;
                    }
                    plane = p;
                }
                out.add(new TileSpec(x, y, plane));
            }
            catch (NumberFormatException ex)
            {
                return null;
            }
        }
        return Collections.unmodifiableList(out);
    }

    static int[] parseTileParam(String raw)
    {
        if (raw == null || raw.trim().isEmpty())
        {
            return null;
        }
        String[] parts = raw.split(",");
        if (parts.length != 3)
        {
            return null;
        }
        try
        {
            int x = Integer.parseInt(parts[0].trim());
            int y = Integer.parseInt(parts[1].trim());
            int plane = Integer.parseInt(parts[2].trim());
            if (plane < 0 || plane > 3)
            {
                return null;
            }
            return new int[]{x, y, plane};
        }
        catch (NumberFormatException ex)
        {
            return null;
        }
    }

    private static Boolean parseBooleanParam(String raw)
    {
        if (raw == null)
        {
            return null;
        }
        String v = raw.trim().toLowerCase(Locale.ROOT);
        if ("true".equals(v) || "1".equals(v) || "yes".equals(v))
        {
            return Boolean.TRUE;
        }
        if ("false".equals(v) || "0".equals(v) || "no".equals(v))
        {
            return Boolean.FALSE;
        }
        return null;
    }

    private static Integer parsePositiveInt(String raw, int min, int max)
    {
        if (raw == null || raw.trim().isEmpty())
        {
            return null;
        }
        try
        {
            int parsed = Integer.parseInt(raw.trim());
            if (parsed <= 0)
            {
                return null;
            }
            return clamp(parsed, min, max);
        }
        catch (NumberFormatException ex)
        {
            return null;
        }
    }

    static Integer parseOptionalIntParam(String rawQuery, String key, int defaultValue, int min, int max)
    {
        Map<String, String> params = parseQueryParams(rawQuery);
        if (!params.containsKey(key))
        {
            return defaultValue;
        }
        return parsePositiveInt(params.get(key), min, max);
    }

    static Integer parseOptionalNonNegativeIntParam(String rawQuery, String key, int defaultValue, int max)
    {
        Map<String, String> params = parseQueryParams(rawQuery);
        if (!params.containsKey(key))
        {
            return defaultValue;
        }
        String raw = params.get(key);
        if (raw == null || raw.trim().isEmpty())
        {
            return null;
        }
        try
        {
            int parsed = Integer.parseInt(raw.trim());
            if (parsed < 0)
            {
                return null;
            }
            return Math.min(parsed, max);
        }
        catch (NumberFormatException ex)
        {
            return null;
        }
    }

    private static void sendJson(HttpExchange exchange, int status, JsonObject body) throws IOException
    {
        byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
        Headers headers = exchange.getResponseHeaders();
        headers.set("Content-Type", "application/json; charset=utf-8");
        headers.set("Cache-Control", "no-store");
        headers.set("X-Content-Type-Options", "nosniff");
        exchange.sendResponseHeaders(status, payload.length);
        try (OutputStream out = exchange.getResponseBody())
        {
            out.write(payload);
        }
    }

    private static void sendJsonError(HttpExchange exchange, int status, String errorCode) throws IOException
    {
        JsonObject err = new JsonObject();
        err.addProperty("ok", false);
        err.addProperty("error", errorCode);
        sendJson(exchange, status, err);
    }

    static String generateBearerToken()
    {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return toHex(bytes);
    }

    private static String toHex(byte[] bytes)
    {
        char[] hex = "0123456789abcdef".toCharArray();
        char[] out = new char[bytes.length * 2];
        for (int i = 0; i < bytes.length; i++)
        {
            int v = bytes[i] & 0xFF;
            out[i * 2] = hex[v >>> 4];
            out[i * 2 + 1] = hex[v & 0x0F];
        }
        return new String(out);
    }

    /**
     * Atomically writes the RPC connection descriptor with POSIX mode {@code 0600}.
     */
    static void writeTokenFile(Path targetPath, int port, String token, long pid, long startedAtMs) throws IOException
    {
        Path parent = targetPath.toAbsolutePath().getParent();
        if (parent != null)
        {
            Files.createDirectories(parent);
        }

        JsonObject meta = new JsonObject();
        meta.addProperty("port", port);
        meta.addProperty("token", token);
        meta.addProperty("pid", pid);
        meta.addProperty("started_at_ms", startedAtMs);
        meta.addProperty("schema", SCHEMA_VERSION);
        byte[] content = (meta.toString() + "\n").getBytes(StandardCharsets.UTF_8);

        boolean posixSupported = FileSystems.getDefault().supportedFileAttributeViews().contains("posix");
        Path tmpFile = posixSupported
            ? Files.createTempFile(parent, ".osrs-terminal-rpc-", ".tmp", PosixFilePermissions.asFileAttribute(MODE_0600))
            : Files.createTempFile(parent, ".osrs-terminal-rpc-", ".tmp");

        try
        {
            Files.write(tmpFile, content);
            if (posixSupported)
            {
                Files.setPosixFilePermissions(tmpFile, MODE_0600);
            }
            try
            {
                Files.move(tmpFile, targetPath, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            }
            catch (AtomicMoveNotSupportedException ex)
            {
                Files.move(tmpFile, targetPath, StandardCopyOption.REPLACE_EXISTING);
            }
            if (posixSupported)
            {
                Files.setPosixFilePermissions(targetPath, MODE_0600);
            }
        }
        catch (IOException ex)
        {
            Files.deleteIfExists(tmpFile);
            throw ex;
        }
    }

    private void cleanupTokenFileIfOwned()
    {
        if (tokenFilePath == null || !Files.isRegularFile(tokenFilePath))
        {
            return;
        }
        try
        {
            String raw = Files.readString(tokenFilePath, StandardCharsets.UTF_8);
            JsonObject obj = GSON.fromJson(raw, JsonObject.class);
            if (obj == null)
            {
                return;
            }
            long filePid = obj.has("pid") ? obj.get("pid").getAsLong() : -1L;
            int filePort = obj.has("port") ? obj.get("port").getAsInt() : -1;
            if (filePid == this.pid && filePort == this.boundPort)
            {
                Files.deleteIfExists(tokenFilePath);
            }
        }
        catch (Exception ex)
        {
            LOG.debug("Skipping token file cleanup: {}", ex.getMessage());
        }
    }

    private static int clamp(int value, int min, int max)
    {
        return Math.max(min, Math.min(max, value));
    }

    private static final class SseSubscriber
    {
        final ArrayBlockingQueue<String> queue = new ArrayBlockingQueue<>(SSE_QUEUE_CAPACITY);
        volatile boolean closed = false;

        void offer(String frame)
        {
            if (closed)
            {
                return;
            }
            if (!queue.offer(frame))
            {
                queue.poll();
                queue.offer(frame);
            }
        }

        void close()
        {
            closed = true;
            queue.clear();
            queue.offer(SSE_CLOSE_SENTINEL);
        }
    }
}
