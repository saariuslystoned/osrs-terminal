package co.saari.osrsterminal.rpc;

import com.google.gson.JsonArray;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import java.awt.Canvas;
import java.awt.Dimension;
import java.awt.Rectangle;
import java.awt.Shape;
import java.awt.Window;
import java.awt.geom.PathIterator;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Queue;
import java.util.Set;
import javax.swing.SwingUtilities;
import net.runelite.api.Actor;
import net.runelite.api.Client;
import net.runelite.api.CollisionData;
import net.runelite.api.EquipmentInventorySlot;
import net.runelite.api.GameState;
import net.runelite.api.GrandExchangeOffer;
import net.runelite.api.GrandExchangeOfferState;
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
import net.runelite.api.Perspective;
import net.runelite.api.Player;
import net.runelite.api.Point;
import net.runelite.api.Prayer;
import net.runelite.api.Quest;
import net.runelite.api.QuestState;
import net.runelite.api.Scene;
import net.runelite.api.Skill;
import net.runelite.api.Tile;
import net.runelite.api.TileItem;
import net.runelite.api.TileObject;
import net.runelite.api.VarClientInt;
import net.runelite.api.VarClientStr;
import net.runelite.api.WallObject;
import net.runelite.api.World;
import net.runelite.api.WorldType;
import net.runelite.api.WorldView;
import net.runelite.api.coords.LocalPoint;
import net.runelite.api.coords.WorldPoint;
import net.runelite.api.gameval.InterfaceID;
import net.runelite.api.gameval.VarbitID;
import net.runelite.api.widgets.ComponentID;
import net.runelite.api.widgets.Widget;

/**
 * Pure read-only serializer that builds contract-aligned JSON payloads from RuneLite {@link Client} state.
 *
 * <p>All methods accepting {@link Client} MUST be invoked on the RuneLite {@code ClientThread}.
 * Never emits plaintext local player names, login emails, tokens, or bystander player identities.</p>
 */
public final class SnapshotBuilder
{
    private static final int MENU_HEADER_HEIGHT = 19;
    private static final int MENU_ROW_HEIGHT = 15;
    private static final int RECENT_HITSPLAT_COMBAT_TICKS = 8;
    private static final int VARP_RUN_ENABLED = 173;
    private static final int GROUP_DIALOG_DOUBLE_SPRITE = 11;
    private static final int GROUP_DIALOG_SPRITE = 193;
    private static final int GROUP_DIALOG_PLAYER = 217;
    private static final int GROUP_DIALOG_OPTION = 219;
    private static final int GROUP_MESSAGEBOX = 229;
    private static final int GROUP_DIALOG_NPC = 231;
    private static final int GROUP_LEVEL_UP = 233;
    private static final int GROUP_GRAND_EXCHANGE = 465;
    private static final int GROUP_CHATBOX = 162;
    private static final int GROUP_BANK = 12;
    private static final int GROUP_PORTAL_NEXUS = 17;
    private static final int GROUP_HOUSE_BOARD = 52;
    private static final int GROUP_WORLD_SWITCHER = 69;
    private static final int GROUP_CHARTER_SHIP = 72;
    private static final int GROUP_GROUPING = 76;
    private static final int GROUP_GLIDER_MAP = 138;
    private static final int GROUP_QUEST_SCROLL = 153;
    private static final int GROUP_QUEST_JOURNAL = 119;
    private static final int GROUP_MINIMAP_ORBS = 160;
    private static final int GROUP_ADVENTURE_MENU = 187;
    private static final int GROUP_MENU_NEW = 947;
    private static final int GROUP_CLUE_TEXT = 203;
    private static final int GROUP_AUTOCAST_PICKER = 201;
    private static final int GROUP_CLUE_MAP_PRIMARY = 205;
    private static final int GROUP_SPELLBOOK = 218;
    private static final int GROUP_MAKEX = 270;
    private static final int GROUP_SHOP = 300;
    private static final int GROUP_PUZZLE_BOX = 306;
    private static final int GROUP_SMITHING_ANVIL = 312;
    private static final int GROUP_WELCOME_SCREEN = 378;
    private static final int GROUP_FAIRY_RING_LOG = 381;
    private static final int GROUP_WORN_ITEMS = 387;
    private static final int GROUP_FAIRY_RING = 398;
    private static final int GROUP_JEWELLERY_MOULD = 446;
    private static final int GROUP_PRAYER = 541;
    private static final int GROUP_JEWELLERY_BOX = 590;
    private static final int GROUP_SIDE_CHANNELS = 707;
    private static final int INVENTORY_CAPACITY = 28;
    private static final int GE_SLOT_COUNT = 8;
    private static final int MAX_GE_SEARCH_RESULTS = 16;
    private static final int MAX_BANK_VISIBLE_ITEMS = 120;
    private static final int MAX_VISIBLE_SPELLS = 80;
    private static final int MAX_POH_HOSTS = 64;
    private static final int MAX_WORLD_SWITCHER_ROWS = 32;
    private static final int MAX_FAIRY_RING_LOG_ENTRIES = 64;
    private static final int ITEM_COINS = 995;
    private static final int INPUT_TYPE_GE_SEARCH = 14;
    private static final int VARP_SLAYER_COUNT = 394;
    private static final int VARP_SLAYER_TARGET = 395;
    private static final int VARP_CURRENT_GE_ITEM = 1151;
    private static final int VARP_BIRDHOUSE_BASE = 1626;
    private static final int VARBIT_CUTSCENE_STATUS = 542;
    private static final int VARBIT_BANK_REQUESTED_QUANTITY = 3960;
    private static final int VARBIT_FAIRY_RING_LEFT = 3985;
    private static final int VARBIT_FAIRY_RING_MIDDLE = 3986;
    private static final int VARBIT_FAIRY_RING_RIGHT = 3987;
    private static final int VARBIT_SLAYER_MASTER = 4067;
    private static final int VARBIT_BANK_ACTIVE_TAB = 4150;
    private static final int VARBIT_FARMING_BASE = 4771;
    private static final int VARBIT_GE_NEWOFFER_QUANTITY = 4396;
    private static final int VARBIT_GE_NEWOFFER_TYPE = 4397;
    private static final int VARBIT_GE_NEWOFFER_PRICE = 4398;
    private static final int VARBIT_GE_SELECTED_SLOT = 4439;
    private static final int VARBIT_SHIFT_DROP_LEGACY = 5542;
    private static final int VARBIT_SHIFT_DROP_DESKTOP = 11556;
    private static final int VARBIT_SPELLBOOK = 4070;
    private static final int VARBIT_QUICK_PRAYER_ACTIVE = 4103;
    private static final int VARBIT_QUICK_PRAYER_MASK = 4102;
    private static final int VARBIT_AUTOCAST_SPELL = 276;
    private static final int VARBIT_BANK_QUANTITY_MODE = 6590;
    private static final int VARBIT_BANK_WITHDRAW_NOTES = 3958;
    private static final int VARP_AUTO_RETALIATE = 172;
    private static final int VARP_SPECIAL_ATTACK_PERCENT = 300;
    private static final int VARP_SPECIAL_ATTACK_ENABLED = 301;
    private static final int ALCH_COOLDOWN_DURATION = 5;

    private SnapshotBuilder()
    {
    }

    /**
     * Immutable cached view of the bank contents from the last time the bank container was observed.
     */
    public static final class BankCache
    {
        public static final BankCache EMPTY = new BankCache(Collections.emptyList(), null);

        private final List<BankItem> items;
        private final Integer lastSeenTick;

        public BankCache(List<BankItem> items, Integer lastSeenTick)
        {
            this.items = items == null
                ? Collections.emptyList()
                : Collections.unmodifiableList(new ArrayList<>(items));
            this.lastSeenTick = lastSeenTick;
        }

        public List<BankItem> getItems()
        {
            return items;
        }

        public Integer getLastSeenTick()
        {
            return lastSeenTick;
        }
    }

    public static final class BankItem
    {
        private final int id;
        private final int qty;

        public BankItem(int id, int qty)
        {
            this.id = id;
            this.qty = qty;
        }

        public int getId()
        {
            return id;
        }

        public int getQty()
        {
            return qty;
        }
    }

    /**
     * Immutable snapshot of plugin-maintained ring buffers (bank, selections, chat, hitsplats, xp drops, idle ticks).
     */
    public static final class RuntimeState
    {
        public static final RuntimeState EMPTY = new RuntimeState(
            BankCache.EMPTY,
            null,
            Collections.emptyList(),
            Collections.emptyList(),
            Collections.emptyList(),
            Collections.emptyList(),
            0
        );

        private final BankCache bankCache;
        private final JsonObject lastSelection;
        private final List<JsonObject> recentSelections;
        private final List<JsonObject> recentChat;
        private final List<JsonObject> recentHitsplats;
        private final List<JsonObject> recentXpDrops;
        private final List<JsonObject> recentVarbitDiffs;
        private final int idleTicks;

        public RuntimeState(
            BankCache bankCache,
            JsonObject lastSelection,
            List<JsonObject> recentSelections,
            List<JsonObject> recentChat,
            List<JsonObject> recentHitsplats)
        {
            this(bankCache, lastSelection, recentSelections, recentChat, recentHitsplats,
                Collections.emptyList(), Collections.emptyList(), 0);
        }

        public RuntimeState(
            BankCache bankCache,
            JsonObject lastSelection,
            List<JsonObject> recentSelections,
            List<JsonObject> recentChat,
            List<JsonObject> recentHitsplats,
            List<JsonObject> recentXpDrops,
            int idleTicks)
        {
            this(bankCache, lastSelection, recentSelections, recentChat, recentHitsplats,
                recentXpDrops, Collections.emptyList(), idleTicks);
        }

        public RuntimeState(
            BankCache bankCache,
            JsonObject lastSelection,
            List<JsonObject> recentSelections,
            List<JsonObject> recentChat,
            List<JsonObject> recentHitsplats,
            List<JsonObject> recentXpDrops,
            List<JsonObject> recentVarbitDiffs,
            int idleTicks)
        {
            this.bankCache = bankCache != null ? bankCache : BankCache.EMPTY;
            this.lastSelection = lastSelection;
            this.recentSelections = recentSelections != null
                ? Collections.unmodifiableList(new ArrayList<>(recentSelections))
                : Collections.emptyList();
            this.recentChat = recentChat != null
                ? Collections.unmodifiableList(new ArrayList<>(recentChat))
                : Collections.emptyList();
            this.recentHitsplats = recentHitsplats != null
                ? Collections.unmodifiableList(new ArrayList<>(recentHitsplats))
                : Collections.emptyList();
            this.recentXpDrops = recentXpDrops != null
                ? Collections.unmodifiableList(new ArrayList<>(recentXpDrops))
                : Collections.emptyList();
            this.recentVarbitDiffs = recentVarbitDiffs != null
                ? Collections.unmodifiableList(new ArrayList<>(recentVarbitDiffs))
                : Collections.emptyList();
            this.idleTicks = Math.max(0, idleTicks);
        }

        public BankCache getBankCache()
        {
            return bankCache;
        }

        public JsonObject getLastSelection()
        {
            return lastSelection;
        }

        public List<JsonObject> getRecentSelections()
        {
            return recentSelections;
        }

        public List<JsonObject> getRecentChat()
        {
            return recentChat;
        }

        public List<JsonObject> getRecentHitsplats()
        {
            return recentHitsplats;
        }

        public List<JsonObject> getRecentXpDrops()
        {
            return recentXpDrops;
        }

        public List<JsonObject> getRecentVarbitDiffs()
        {
            return recentVarbitDiffs;
        }

        public int getIdleTicks()
        {
            return idleTicks;
        }
    }

    public static JsonObject buildHealth(Client client)
    {
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        int tick = client != null ? client.getTickCount() : 0;
        int world = client != null ? client.getWorld() : 0;
        return buildHealth(tick, loggedIn, world);
    }

    public static JsonObject buildHealth(int tick, boolean loggedIn, int world)
    {
        JsonObject out = new JsonObject();
        out.addProperty("ok", true);
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("tick", tick);
        out.addProperty("logged_in", loggedIn);
        out.addProperty("world", world);
        return out;
    }

    public static JsonObject buildPlayerOnly(Client client)
    {
        return buildPlayerOnly(client, 0);
    }

    public static JsonObject buildPlayerOnly(Client client, int idleTicks)
    {
        return buildPlayerOnly(client, idleTicks, Collections.<JsonObject>emptyList());
    }

    public static JsonObject buildPlayerOnly(Client client, int idleTicks, List<JsonObject> recentChat)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);
        out.addProperty("world", client != null ? client.getWorld() : 0);
        out.add("player", (loggedIn && client != null) ? buildPlayer(client, idleTicks) : emptyPlayerObject());
        out.add("recent_chat", copyJsonList(lastN(recentChat, 8)));
        return out;
    }

    private static List<JsonObject> lastN(List<JsonObject> list, int n)
    {
        if (list == null || list.isEmpty() || list.size() <= n)
        {
            return list != null ? list : Collections.<JsonObject>emptyList();
        }
        return new ArrayList<>(list.subList(list.size() - n, list.size()));
    }

    public static JsonObject buildInventoryOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        JsonArray inv = (loggedIn && client != null) ? buildInventory(client) : new JsonArray();
        out.add("inventory", inv);
        out.add("inventory_meta", buildInventoryMeta(inv));
        if (loggedIn && client != null)
        {
            out.addProperty("active_tab", readActiveTab(client));
            out.add("tabs", buildTabs(client));
            out.addProperty("shift_drop_enabled", isShiftDropEnabled(client));
            out.add("selected_widget", buildSelectedWidget(client));
        }
        else
        {
            out.add("active_tab", JsonNull.INSTANCE);
            out.add("tabs", new JsonObject());
            out.addProperty("shift_drop_enabled", false);
            out.add("selected_widget", emptySelectedWidgetObject());
        }
        return out;
    }

    public static JsonObject buildGeOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("open", false);
            out.addProperty("mode", "closed");
            out.add("collect_box", JsonNull.INSTANCE);
            out.add("collect_to_inv_box", JsonNull.INSTANCE);
            out.add("collect_to_bank_box", JsonNull.INSTANCE);
            out.add("slot_collect_boxes", new JsonArray());
            out.add("slots", buildEmptyGeSlots());
            out.add("setup", emptyGeSetupObject());
            out.add("search_results", new JsonArray());
            out.add("input_prompt", emptyInputPromptObject());
            out.addProperty("inventory_coins", 0);
            return out;
        }

        Widget geMain = visibleWidget(client, GROUP_GRAND_EXCHANGE, 2);
        Widget geSlot0 = visibleWidget(client, GROUP_GRAND_EXCHANGE, 7);
        boolean open = geMain != null || geSlot0 != null;

        JsonArray collectBox = open ? resolveGeCollectBox(client) : null;
        JsonArray collectToInvBox = open ? resolveGeCollectVariantBox(client, "collect to inventory", 2) : null;
        JsonArray collectToBankBox = open ? resolveGeCollectVariantBox(client, "collect to bank", 3) : null;
        JsonArray slots = buildGeSlotsWithBoxes(client, open);
        JsonObject setup = open ? buildGeSetup(client) : emptyGeSetupObject();
        JsonArray searchResults = buildGeSearchResults(client);
        JsonObject inputPrompt = buildInputPrompt(client);
        int coins = countInventoryItem(client, ITEM_COINS);

        String mode = resolveGeMode(client, open, geSlot0 != null, setup, searchResults, inputPrompt);
        JsonArray slotCollectBoxes = (open && "offer_status".equals(mode))
            ? buildGeSlotCollectBoxes(client)
            : new JsonArray();

        out.addProperty("open", open);
        out.addProperty("mode", mode);
        addNullable(out, "collect_box", collectBox);
        addNullable(out, "collect_to_inv_box", collectToInvBox);
        addNullable(out, "collect_to_bank_box", collectToBankBox);
        out.add("slot_collect_boxes", slotCollectBoxes);
        out.add("slots", slots);
        out.add("setup", setup);
        out.add("search_results", searchResults);
        out.add("input_prompt", inputPrompt);
        out.addProperty("inventory_coins", coins);
        return out;
    }

    public static JsonObject buildBankOnly(Client client, String nameFilter)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("open", false);
            out.addProperty("withdraw_mode", "1");
            out.addProperty("withdraw_as_note", false);
            out.addProperty("withdraw_x_value", 0);
            out.addProperty("active_bank_tab", 0);
            out.add("tabs", new JsonArray());
            out.add("scroll_bounds", JsonNull.INSTANCE);
            out.addProperty("scroll_y", 0);
            out.addProperty("scroll_height", 0);
            out.add("controls", emptyBankControlsObject());
            out.add("visible_items", new JsonArray());
            out.addProperty("total_items", 0);
            out.add("input_prompt", emptyInputPromptObject());
            return out;
        }

        Widget itemContainer = visibleWidget(client, ComponentID.BANK_ITEM_CONTAINER);
        if (itemContainer == null)
        {
            itemContainer = visibleWidget(client, GROUP_BANK, 13);
        }
        boolean open = itemContainer != null;

        out.addProperty("open", open);
        out.addProperty("withdraw_mode", decodeBankWithdrawMode(readVarbitSafe(client, VARBIT_BANK_QUANTITY_MODE)));
        out.addProperty("withdraw_as_note", readVarbitSafe(client, VARBIT_BANK_WITHDRAW_NOTES) == 1);
        out.addProperty("withdraw_x_value", Math.max(0, readVarbitSafe(client, VARBIT_BANK_REQUESTED_QUANTITY)));
        out.addProperty("active_bank_tab", Math.max(0, readVarbitSafe(client, VARBIT_BANK_ACTIVE_TAB)));
        out.add("tabs", open ? buildBankTabs(client) : new JsonArray());
        addNullable(out, "scroll_bounds", open ? widgetBoundsArray(itemContainer) : null);
        out.addProperty("scroll_y", open ? Math.max(0, itemContainer.getScrollY()) : 0);
        out.addProperty("scroll_height", open ? Math.max(0, itemContainer.getScrollHeight()) : 0);
        out.add("controls", open ? buildBankControls(client) : emptyBankControlsObject());
        out.add("visible_items", open ? buildBankVisibleItems(client, itemContainer, nameFilter) : new JsonArray());
        out.addProperty("total_items", countContainerNonEmpty(client.getItemContainer(InventoryID.BANK)));
        out.add("input_prompt", buildInputPrompt(client));
        return out;
    }

    static String decodeBankWithdrawMode(int varbitValue)
    {
        switch (varbitValue)
        {
            case 1: return "5";
            case 2: return "10";
            case 3: return "x";
            case 4: return "all";
            default: return "1";
        }
    }

    private static int readVarbitSafe(Client client, int varbitId)
    {
        try
        {
            return client.getVarbitValue(varbitId);
        }
        catch (Exception ignored)
        {
            return 0;
        }
    }

    private static JsonObject emptyBankControlsObject()
    {
        JsonObject c = new JsonObject();
        c.add("deposit_inventory_box", JsonNull.INSTANCE);
        c.add("deposit_equipment_box", JsonNull.INSTANCE);
        c.add("search_box", JsonNull.INSTANCE);
        c.add("close_box", JsonNull.INSTANCE);
        c.add("note_toggle_box", JsonNull.INSTANCE);
        c.add("qty_1_box", JsonNull.INSTANCE);
        c.add("qty_5_box", JsonNull.INSTANCE);
        c.add("qty_10_box", JsonNull.INSTANCE);
        c.add("qty_x_box", JsonNull.INSTANCE);
        c.add("qty_all_box", JsonNull.INSTANCE);
        return c;
    }

    private static JsonObject buildBankControls(Client client)
    {
        JsonArray depositInv = null;
        JsonArray depositEq = null;
        JsonArray searchBox = null;
        JsonArray closeBox = null;
        JsonArray noteToggle = null;
        JsonArray itemToggleFallback = null;
        JsonArray qty1 = null;
        JsonArray qty5 = null;
        JsonArray qty10 = null;
        JsonArray qtyX = null;
        JsonArray qtyAll = null;

        for (int childId = 0; childId <= 60; childId++)
        {
            Widget root = visibleWidget(client, GROUP_BANK, childId);
            if (root == null)
            {
                continue;
            }
            List<Widget> nodes = new ArrayList<>();
            nodes.add(root);
            nodes.addAll(allWidgetChildren(root));

            for (Widget w : nodes)
            {
                if (w == null || w.isHidden())
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(w);
                if (box == null)
                {
                    continue;
                }
                String text = sanitizeText(w.getText()).toLowerCase(Locale.ROOT);
                String name = sanitizeText(w.getName()).toLowerCase(Locale.ROOT);
                String action = firstNonEmptyAction(w.getActions()).toLowerCase(Locale.ROOT);
                String combined = (action + " " + name + " " + text).trim();
                if (combined.isEmpty())
                {
                    continue;
                }

                if (depositInv == null && combined.contains("deposit inventory"))
                {
                    depositInv = box;
                }
                if (depositEq == null && combined.contains("deposit worn"))
                {
                    depositEq = box;
                }
                if (searchBox == null && (action.equals("search") || name.equals("search") || text.equals("search")
                    || action.contains("search")))
                {
                    searchBox = box;
                }
                if (closeBox == null && (action.equals("close") || name.equals("close") || text.equals("close")))
                {
                    closeBox = box;
                }
                if (noteToggle == null && (action.equals("note") || name.equals("note") || text.equals("note")))
                {
                    noteToggle = box;
                }
                if (itemToggleFallback == null && (action.equals("item") || name.equals("item") || text.equals("item")))
                {
                    itemToggleFallback = box;
                }
                if (qty1 == null && matchesBankQtyControl(text, action, combined, "1"))
                {
                    qty1 = box;
                }
                if (qty5 == null && matchesBankQtyControl(text, action, combined, "5"))
                {
                    qty5 = box;
                }
                if (qty10 == null && matchesBankQtyControl(text, action, combined, "10"))
                {
                    qty10 = box;
                }
                if (qtyX == null && (matchesBankQtyControl(text, action, combined, "x")
                    || combined.contains("set custom quantity")))
                {
                    qtyX = box;
                }
                if (qtyAll == null && matchesBankQtyControl(text, action, combined, "all"))
                {
                    qtyAll = box;
                }
            }
        }

        if (noteToggle == null)
        {
            noteToggle = itemToggleFallback;
        }

        JsonObject c = new JsonObject();
        addNullable(c, "deposit_inventory_box", depositInv);
        addNullable(c, "deposit_equipment_box", depositEq);
        addNullable(c, "search_box", searchBox);
        addNullable(c, "close_box", closeBox);
        addNullable(c, "note_toggle_box", noteToggle);
        addNullable(c, "qty_1_box", qty1);
        addNullable(c, "qty_5_box", qty5);
        addNullable(c, "qty_10_box", qty10);
        addNullable(c, "qty_x_box", qtyX);
        addNullable(c, "qty_all_box", qtyAll);
        return c;
    }

    private static boolean matchesBankQtyControl(String text, String action, String combined, String expectedToken)
    {
        if (text.equals(expectedToken) || action.equals(expectedToken))
        {
            return true;
        }
        String prefix = "default quantity:";
        int idx = combined.indexOf(prefix);
        while (idx >= 0)
        {
            int pos = idx + prefix.length();
            while (pos < combined.length() && Character.isWhitespace(combined.charAt(pos)))
            {
                pos++;
            }
            int end = pos;
            while (end < combined.length() && Character.isLetterOrDigit(combined.charAt(end)))
            {
                end++;
            }
            if (end > pos && combined.substring(pos, end).equals(expectedToken))
            {
                return true;
            }
            idx = combined.indexOf(prefix, end);
        }
        return false;
    }

    private static JsonArray buildBankVisibleItems(Client client, Widget itemContainer, String nameFilter)
    {
        JsonArray out = new JsonArray();
        if (itemContainer == null)
        {
            return out;
        }
        Widget[] children = directSlotChildren(itemContainer);
        if (children == null || children.length == 0)
        {
            return out;
        }
        Rectangle containerBounds = itemContainer.getBounds();
        boolean checkClip = containerBounds != null && !containerBounds.isEmpty();
        String lowerNeedle = (nameFilter != null && !nameFilter.isEmpty())
            ? nameFilter.toLowerCase(Locale.ROOT)
            : null;

        for (int slot = 0; slot < children.length && out.size() < MAX_BANK_VISIBLE_ITEMS; slot++)
        {
            Widget child = children[slot];
            if (child == null || child.isHidden())
            {
                continue;
            }
            int itemId = child.getItemId();
            int qty = child.getItemQuantity();
            if (itemId <= 0 || qty <= 0)
            {
                continue;
            }
            Rectangle bounds = child.getBounds();
            if (checkClip && bounds != null && !bounds.isEmpty() && !containerBounds.intersects(bounds))
            {
                continue;
            }
            String name = sanitizeText(child.getName());
            if (name.isEmpty())
            {
                name = resolveItemName(client, itemId);
            }
            if (!matchesName(name, lowerNeedle))
            {
                continue;
            }
            JsonObject row = new JsonObject();
            row.addProperty("slot", slot);
            row.addProperty("id", itemId);
            row.addProperty("name", name);
            row.addProperty("qty", qty);
            addNullable(row, "box", (bounds != null && !bounds.isEmpty()) ? rect(bounds) : null);
            out.add(row);
        }
        return out;
    }

    private static int countContainerNonEmpty(ItemContainer container)
    {
        if (container == null)
        {
            return 0;
        }
        Item[] items = container.getItems();
        if (items == null)
        {
            return 0;
        }
        int count = 0;
        for (Item item : items)
        {
            if (item != null && item.getId() >= 0 && item.getQuantity() > 0)
            {
                count++;
            }
        }
        return count;
    }

    public static JsonObject buildMakexOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        JsonObject mx = (loggedIn && client != null) ? buildMakexObject(client) : emptyMakexObject();
        out.addProperty("open", mx.get("open").getAsBoolean());
        out.addProperty("interface", mx.get("interface").getAsString());
        out.addProperty("bar_count", mx.get("bar_count").getAsInt());
        out.addProperty("qty_mode", mx.get("qty_mode").getAsString());
        out.add("title", mx.get("title"));
        out.add("items", mx.get("items"));
        return out;
    }

    private static final int[] METAL_BAR_IDS = new int[]{
        2349, 9467, 2351, 2355, 2353, 2357, 2359, 2361, 2363, 13354
    };

    private static int countInventoryMetalBars(Client client)
    {
        if (client == null)
        {
            return 0;
        }
        int total = 0;
        for (int barId : METAL_BAR_IDS)
        {
            total += countInventoryItem(client, barId);
        }
        return total;
    }

    static JsonObject buildMakexObject(Client client)
    {
        if (client == null)
        {
            return emptyMakexObject();
        }
        int barCount = countInventoryMetalBars(client);

        Widget root = visibleWidget(client, GROUP_MAKEX, 0);
        Widget firstSlot = visibleWidget(client, GROUP_MAKEX, 14);
        boolean makexOpen = root != null || firstSlot != null;
        if (makexOpen)
        {
            Widget titleWidget = visibleWidget(client, GROUP_MAKEX, 5);
            String title = titleWidget != null ? sanitizeText(titleWidget.getText()) : "";

            JsonArray items = new JsonArray();
            int ordinal = 1;
            for (int childId = 14; childId <= 23; childId++)
            {
                Widget w = visibleWidget(client, GROUP_MAKEX, childId);
                if (w == null)
                {
                    continue;
                }
                int itemId = w.getItemId();
                String name = sanitizeText(w.getName());
                if (name.isEmpty())
                {
                    name = sanitizeText(w.getText());
                }
                if (itemId <= 0 || name.isEmpty())
                {
                    for (Widget sub : allWidgetChildren(w))
                    {
                        if (sub == null || sub.isHidden())
                        {
                            continue;
                        }
                        if (itemId <= 0 && sub.getItemId() > 0)
                        {
                            itemId = sub.getItemId();
                        }
                        if (name.isEmpty())
                        {
                            String subName = sanitizeText(sub.getName());
                            if (!subName.isEmpty())
                            {
                                name = subName;
                            }
                            else
                            {
                                String subText = sanitizeText(sub.getText());
                                if (!subText.isEmpty())
                                {
                                    name = subText;
                                }
                            }
                        }
                    }
                }
                if (name.isEmpty() && itemId > 0)
                {
                    name = resolveItemName(client, itemId);
                }
                if (itemId <= 0 && name.isEmpty())
                {
                    continue;
                }
                JsonObject row = new JsonObject();
                row.addProperty("key", String.valueOf(ordinal));
                row.addProperty("index", ordinal);
                row.addProperty("item_id", Math.max(0, itemId));
                row.addProperty("name", name);
                row.addProperty("bars_required", 0);
                row.addProperty("eligible", true);
                addNullable(row, "box", widgetBoundsArray(w));
                row.addProperty("is_default_space", ordinal == 1);
                items.add(row);
                ordinal++;
            }

            JsonObject mx = new JsonObject();
            mx.addProperty("open", true);
            mx.addProperty("interface", "makex");
            mx.addProperty("bar_count", barCount);
            mx.addProperty("qty_mode", "all");
            mx.addProperty("title", title);
            mx.add("items", items);
            return mx;
        }

        // Smithing Anvil (Group 312)
        Widget anvilRoot = visibleWidget(client, GROUP_SMITHING_ANVIL, 0);
        Widget anvilDagger = visibleWidget(client, GROUP_SMITHING_ANVIL, 9);
        if (anvilRoot != null || anvilDagger != null)
        {
            JsonArray items = new JsonArray();
            int ordinal = 1;
            for (int childId = 9; childId <= 38; childId++)
            {
                Widget w = visibleWidget(client, GROUP_SMITHING_ANVIL, childId);
                if (w == null)
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(w);
                if (box == null)
                {
                    continue;
                }
                int itemId = w.getItemId();
                String name = sanitizeText(w.getName());
                int barsReq = 1;
                boolean redText = false;
                String rawSelf = w.getText();
                if (rawSelf != null && rawSelf.toLowerCase(Locale.ROOT).contains("ff0000"))
                {
                    redText = true;
                }
                for (Widget sub : allWidgetChildren(w))
                {
                    if (sub == null || sub.isHidden())
                    {
                        continue;
                    }
                    if (itemId <= 0 && sub.getItemId() > 0)
                    {
                        itemId = sub.getItemId();
                    }
                    String rawSub = sub.getText();
                    if (rawSub != null && rawSub.toLowerCase(Locale.ROOT).contains("ff0000"))
                    {
                        redText = true;
                    }
                    String subText = sanitizeText(rawSub);
                    if (!subText.isEmpty())
                    {
                        String low = subText.toLowerCase(Locale.ROOT);
                        if (low.contains("bar"))
                        {
                            int parsedBars = parseCoinsInt(subText);
                            if (parsedBars > 0)
                            {
                                barsReq = parsedBars;
                            }
                        }
                        else if (name.isEmpty())
                        {
                            name = subText;
                        }
                    }
                }
                if (name.isEmpty() && itemId > 0)
                {
                    name = resolveItemName(client, itemId);
                }
                if (itemId <= 0 && name.isEmpty())
                {
                    continue;
                }
                boolean eligible = !redText && (barCount == 0 || barCount >= barsReq);
                JsonObject row = new JsonObject();
                row.addProperty("index", ordinal++);
                row.addProperty("name", name);
                row.addProperty("item_id", Math.max(0, itemId));
                row.addProperty("bars_required", barsReq);
                row.addProperty("eligible", eligible);
                row.add("box", box);
                items.add(row);
            }
            JsonObject mx = new JsonObject();
            mx.addProperty("open", true);
            mx.addProperty("interface", "anvil");
            mx.addProperty("bar_count", barCount);
            mx.addProperty("qty_mode", detectSmithingQtyMode(client));
            mx.addProperty("title", "Smithing Anvil");
            mx.add("items", items);
            return mx;
        }

        // Jewellery Mould (Group 446)
        Widget mouldRoot = visibleWidget(client, GROUP_JEWELLERY_MOULD, 0);
        Widget mouldRing = visibleWidget(client, GROUP_JEWELLERY_MOULD, 8);
        if (mouldRoot != null || mouldRing != null)
        {
            JsonArray items = new JsonArray();
            int ordinal = 1;
            for (int childId = 8; childId <= 60; childId++)
            {
                Widget w = visibleWidget(client, GROUP_JEWELLERY_MOULD, childId);
                if (w == null)
                {
                    continue;
                }
                int itemId = w.getItemId();
                String action = firstNonEmptyAction(w.getActions());
                if (itemId <= 0 && !action.toLowerCase(Locale.ROOT).contains("make"))
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(w);
                if (box == null)
                {
                    continue;
                }
                String name = sanitizeText(w.getName());
                if (name.isEmpty() && itemId > 0)
                {
                    name = resolveItemName(client, itemId);
                }
                if (name.isEmpty())
                {
                    name = sanitizeText(w.getText());
                }
                if (name.isEmpty())
                {
                    continue;
                }
                String rawSelf = w.getText();
                boolean eligible = (rawSelf == null || !rawSelf.toLowerCase(Locale.ROOT).contains("ff0000"))
                    && !action.isEmpty();
                if (action.isEmpty() && itemId > 0)
                {
                    eligible = (rawSelf == null || !rawSelf.toLowerCase(Locale.ROOT).contains("ff0000"));
                }
                JsonObject row = new JsonObject();
                row.addProperty("index", ordinal++);
                row.addProperty("name", name);
                row.addProperty("item_id", Math.max(0, itemId));
                row.addProperty("bars_required", 1);
                row.addProperty("eligible", eligible);
                row.add("box", box);
                items.add(row);
            }
            JsonObject mx = new JsonObject();
            mx.addProperty("open", true);
            mx.addProperty("interface", "jewellery_mould");
            mx.addProperty("bar_count", barCount);
            mx.addProperty("qty_mode", "all");
            mx.addProperty("title", "Jewellery Mould");
            mx.add("items", items);
            return mx;
        }

        return emptyMakexObject();
    }

    private static String detectSmithingQtyMode(Client client)
    {
        int[] btnChildren = new int[]{3, 4, 5, 6, 7};
        String[] labels = new String[]{"1", "5", "10", "x", "all"};
        for (int i = 0; i < btnChildren.length; i++)
        {
            Widget w = visibleWidget(client, GROUP_SMITHING_ANVIL, btnChildren[i]);
            if (w != null && w.getText() != null && w.getText().toLowerCase(Locale.ROOT).contains("ffffff"))
            {
                return labels[i];
            }
        }
        return "all";
    }

    private static JsonObject emptyMakexObject()
    {
        JsonObject mx = new JsonObject();
        mx.addProperty("open", false);
        mx.addProperty("interface", "none");
        mx.addProperty("bar_count", 0);
        mx.addProperty("qty_mode", "all");
        mx.addProperty("title", "");
        mx.add("items", new JsonArray());
        return mx;
    }

    private static String resolveGeMode(
        Client client,
        boolean open,
        boolean slot0Visible,
        JsonObject setup,
        JsonArray searchResults,
        JsonObject inputPrompt)
    {
        if (!open)
        {
            return "closed";
        }
        boolean promptOpen = inputPrompt != null && inputPrompt.has("open") && inputPrompt.get("open").getAsBoolean();
        int promptType = inputPrompt != null && inputPrompt.has("input_type") ? inputPrompt.get("input_type").getAsInt() : 0;
        String promptTitle = inputPrompt != null && inputPrompt.has("title")
            ? inputPrompt.get("title").getAsString().toLowerCase(Locale.ROOT)
            : "";
        if ((searchResults != null && searchResults.size() > 0)
            || (promptOpen && (promptType == INPUT_TYPE_GE_SEARCH || promptTitle.contains("what would you like to buy"))))
        {
            return "search";
        }
        if (setup != null && setup.has("active") && setup.get("active").getAsBoolean())
        {
            return "offer_setup";
        }
        boolean statusPanelVisible = visibleWidget(client, GROUP_GRAND_EXCHANGE, 15) != null
            || visibleWidget(client, GROUP_GRAND_EXCHANGE, 23) != null;
        boolean backVisible = setup != null && setup.has("back_box") && !setup.get("back_box").isJsonNull();
        if (!slot0Visible && (statusPanelVisible || backVisible))
        {
            return "offer_status";
        }
        return "overview";
    }

    private static JsonArray resolveGeCollectBox(Client client)
    {
        Widget collect = visibleWidget(client, GROUP_GRAND_EXCHANGE, 6);
        if (collect == null)
        {
            return null;
        }
        for (Widget child : allWidgetChildren(collect))
        {
            if (child == null || child.isHidden())
            {
                continue;
            }
            if (hasActionContainingIgnoreCase(child.getActions(), "collect"))
            {
                JsonArray box = widgetBoundsArray(child);
                if (box != null)
                {
                    return box;
                }
            }
        }
        return widgetBoundsArray(collect);
    }

    private static JsonArray resolveGeCollectVariantBox(Client client, String actionNeedle, int fallbackChildIdx)
    {
        Widget collect = visibleWidget(client, GROUP_GRAND_EXCHANGE, 6);
        if (collect == null)
        {
            return null;
        }
        String lowerNeedle = actionNeedle.toLowerCase(Locale.ROOT);
        for (Widget child : allWidgetChildren(collect))
        {
            if (child == null || child.isHidden())
            {
                continue;
            }
            if (widgetMatchesNeedle(child, lowerNeedle))
            {
                JsonArray box = widgetBoundsArray(child);
                if (box != null)
                {
                    return box;
                }
            }
        }
        if (widgetMatchesNeedle(collect, lowerNeedle))
        {
            JsonArray box = widgetBoundsArray(collect);
            if (box != null)
            {
                return box;
            }
        }
        Widget[] direct = directSlotChildren(collect);
        if (direct != null && fallbackChildIdx >= 0 && fallbackChildIdx < direct.length
            && direct[fallbackChildIdx] != null && !direct[fallbackChildIdx].isHidden())
        {
            return widgetBoundsArray(direct[fallbackChildIdx]);
        }
        return null;
    }

    private static boolean widgetMatchesNeedle(Widget w, String lowerNeedle)
    {
        if (w == null || lowerNeedle == null || lowerNeedle.isEmpty())
        {
            return false;
        }
        if (hasActionContainingIgnoreCase(w.getActions(), lowerNeedle))
        {
            return true;
        }
        String text = sanitizeText(w.getText()).toLowerCase(Locale.ROOT);
        if (text.contains(lowerNeedle))
        {
            return true;
        }
        String name = sanitizeText(w.getName()).toLowerCase(Locale.ROOT);
        return name.contains(lowerNeedle);
    }

    private static JsonArray buildGeSlotCollectBoxes(Client client)
    {
        JsonArray out = new JsonArray();
        Widget detailsCollect = visibleWidget(client, GROUP_GRAND_EXCHANGE, 24);
        if (detailsCollect == null)
        {
            return out;
        }
        List<Widget> children = allWidgetChildren(detailsCollect);
        int idx = 0;
        for (Widget child : children)
        {
            if (child == null || child.isHidden())
            {
                continue;
            }
            JsonArray box = widgetBoundsArray(child);
            if (box == null)
            {
                continue;
            }
            int itemId = child.getItemId();
            boolean hasCollectAction = hasActionContainingIgnoreCase(child.getActions(), "collect")
                || hasActionContainingIgnoreCase(child.getActions(), "bank");
            if (itemId <= 0 && !hasCollectAction)
            {
                continue;
            }
            JsonObject row = new JsonObject();
            row.addProperty("slot_index", idx++);
            row.addProperty("item_id", Math.max(0, itemId));
            row.addProperty("item_name", itemId > 0 ? resolveItemName(client, itemId) : sanitizeText(child.getName()));
            row.addProperty("qty", Math.max(0, child.getItemQuantity()));
            row.add("actions", stringArrayNonNull(child.getActions()));
            row.add("box", box);
            out.add(row);
        }
        return out;
    }

    private static JsonArray buildEmptyGeSlots()
    {
        JsonArray slots = new JsonArray();
        for (int i = 0; i < GE_SLOT_COUNT; i++)
        {
            JsonObject row = new JsonObject();
            row.addProperty("slot", i);
            row.addProperty("state", GrandExchangeOfferState.EMPTY.name());
            row.addProperty("item_id", 0);
            row.addProperty("item_name", "");
            row.addProperty("total_qty", 0);
            row.addProperty("qty_sold", 0);
            row.addProperty("price", 0L);
            row.addProperty("spent", 0L);
            row.add("slot_box", JsonNull.INSTANCE);
            row.add("buy_box", JsonNull.INSTANCE);
            row.add("sell_box", JsonNull.INSTANCE);
            slots.add(row);
        }
        return slots;
    }

    private static JsonArray buildGeSlotsWithBoxes(Client client, boolean geOpen)
    {
        GrandExchangeOffer[] offers = client.getGrandExchangeOffers();
        JsonArray slots = new JsonArray();
        for (int i = 0; i < GE_SLOT_COUNT; i++)
        {
            GrandExchangeOffer offer = (offers != null && i < offers.length) ? offers[i] : null;
            GrandExchangeOfferState state = (offer != null && offer.getState() != null)
                ? offer.getState()
                : GrandExchangeOfferState.EMPTY;
            int itemId = offer != null ? offer.getItemId() : 0;
            String itemName = itemId > 0 ? resolveItemName(client, itemId) : "";

            JsonObject row = new JsonObject();
            row.addProperty("slot", i);
            row.addProperty("state", state.name());
            row.addProperty("item_id", itemId);
            row.addProperty("item_name", itemName);
            row.addProperty("total_qty", offer != null ? offer.getTotalQuantity() : 0);
            row.addProperty("qty_sold", offer != null ? offer.getQuantitySold() : 0);
            row.addProperty("price", offer != null ? offer.getPrice() : 0L);
            row.addProperty("spent", offer != null ? offer.getSpent() : 0L);

            JsonArray slotBox = null;
            JsonArray buyBox = null;
            JsonArray sellBox = null;
            if (geOpen)
            {
                Widget slotWidget = visibleWidget(client, GROUP_GRAND_EXCHANGE, 7 + i);
                if (slotWidget != null)
                {
                    slotBox = widgetBoundsArray(slotWidget);
                    List<Widget> children = allWidgetChildren(slotWidget);
                    for (Widget child : children)
                    {
                        if (child == null || child.isHidden())
                        {
                            continue;
                        }
                        if (buyBox == null && (hasActionContainingIgnoreCase(child.getActions(), "create buy offer")
                            || hasActionIgnoreCase(child.getActions(), "buy")))
                        {
                            buyBox = widgetBoundsArray(child);
                        }
                        if (sellBox == null && (hasActionContainingIgnoreCase(child.getActions(), "create sell offer")
                            || hasActionIgnoreCase(child.getActions(), "sell")))
                        {
                            sellBox = widgetBoundsArray(child);
                        }
                    }
                    if (state == GrandExchangeOfferState.EMPTY)
                    {
                        Widget[] direct = directSlotChildren(slotWidget);
                        if (buyBox == null && direct != null && direct.length > 3
                            && direct[3] != null && !direct[3].isHidden())
                        {
                            buyBox = widgetBoundsArray(direct[3]);
                        }
                        if (sellBox == null && direct != null && direct.length > 4
                            && direct[4] != null && !direct[4].isHidden())
                        {
                            sellBox = widgetBoundsArray(direct[4]);
                        }
                    }
                }
            }

            addNullable(row, "slot_box", slotBox);
            addNullable(row, "buy_box", buyBox);
            addNullable(row, "sell_box", sellBox);
            slots.add(row);
        }
        return slots;
    }

    private static JsonObject buildGeSetup(Client client)
    {
        JsonArray chooseItemBox = null;
        JsonArray qtyInputBox = null;
        JsonArray priceInputBox = null;
        JsonArray pricePlus5Box = null;
        JsonArray priceMinus5Box = null;
        JsonArray guidePriceBox = null;
        JsonArray confirmBox = null;
        JsonArray backBox = null;
        JsonArray controls = new JsonArray();
        Set<String> seenControls = new HashSet<>();

        Widget backWidget = visibleWidget(client, GROUP_GRAND_EXCHANGE, 4);
        if (backWidget != null)
        {
            backBox = widgetBoundsArray(backWidget);
        }

        for (int childId = 25; childId <= 30; childId++)
        {
            Widget panel = visibleWidget(client, GROUP_GRAND_EXCHANGE, childId);
            if (panel == null)
            {
                continue;
            }
            List<Widget> candidates = new ArrayList<>();
            candidates.add(panel);
            candidates.addAll(allWidgetChildren(panel));

            for (Widget w : candidates)
            {
                if (w == null || w.isHidden())
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(w);
                if (box == null)
                {
                    continue;
                }
                String action = firstNonEmptyAction(w.getActions());
                String text = sanitizeText(w.getText());
                String name = sanitizeText(w.getName());
                String label = !text.isEmpty() ? text : (!name.isEmpty() ? name : action);

                if (action.isEmpty() && !isGeControlLabel(label))
                {
                    continue;
                }
                if (label.isEmpty())
                {
                    continue;
                }

                String lowerLabel = label.toLowerCase(Locale.ROOT);
                String lowerAction = action.toLowerCase(Locale.ROOT);
                if (chooseItemBox == null && ("choose item".equals(lowerLabel) || "choose item".equals(lowerAction)))
                {
                    chooseItemBox = box;
                }
                if (qtyInputBox == null && ("enter quantity".equals(lowerLabel) || "enter quantity".equals(lowerAction)))
                {
                    qtyInputBox = box;
                }
                if (priceInputBox == null && ("enter price".equals(lowerLabel) || "enter price".equals(lowerAction)))
                {
                    priceInputBox = box;
                }
                if (pricePlus5Box == null && ("+5%".equals(lowerLabel) || "+5%".equals(lowerAction)))
                {
                    pricePlus5Box = box;
                }
                if (priceMinus5Box == null && ("-5%".equals(lowerLabel) || "-5%".equals(lowerAction)))
                {
                    priceMinus5Box = box;
                }
                if (guidePriceBox == null && ("guide price".equals(lowerLabel) || "guide price".equals(lowerAction)))
                {
                    guidePriceBox = box;
                }
                if (confirmBox == null && (lowerLabel.contains("confirm") || lowerAction.contains("confirm")))
                {
                    confirmBox = box;
                }
                if (backBox == null && ("back".equals(lowerLabel) || "back".equals(lowerAction)))
                {
                    backBox = box;
                }

                String key = label + "|" + action + "|" + box.toString();
                if (!seenControls.add(key))
                {
                    continue;
                }
                JsonObject ctrl = new JsonObject();
                ctrl.addProperty("label", label);
                ctrl.addProperty("action", action);
                ctrl.add("box", box);
                controls.add(ctrl);
            }
        }

        boolean active = confirmBox != null || controls.size() > 0;
        int selectedItemId = active ? readVarpSafe(client, VARP_CURRENT_GE_ITEM) : 0;
        String selectedItemName = null;
        if (active && selectedItemId > 0)
        {
            String resolved = resolveItemName(client, selectedItemId);
            if (!resolved.isEmpty())
            {
                selectedItemName = resolved;
            }
        }

        String offerType = "unknown";
        if (active)
        {
            int rawType = readVarbitSafe(client, VARBIT_GE_NEWOFFER_TYPE);
            if (rawType == 0)
            {
                offerType = "buy";
            }
            else if (rawType == 1)
            {
                offerType = "sell";
            }
        }

        int selectedSlot = active ? readVarbitSafe(client, VARBIT_GE_SELECTED_SLOT) : 0;
        int offerQty = active ? Math.max(0, readVarbitSafe(client, VARBIT_GE_NEWOFFER_QUANTITY)) : 0;
        int offerPrice = 0;
        if (active)
        {
            int vbPrice = readVarbitSafe(client, VARBIT_GE_NEWOFFER_PRICE);
            offerPrice = vbPrice > 0 ? vbPrice : parseGeSetupPrice(client);
        }
        int guidePrice = active ? parseGeGuidePrice(client) : 0;
        long totalCost = (offerQty > 0 && offerPrice > 0) ? ((long) offerQty * (long) offerPrice) : 0L;

        JsonObject setup = new JsonObject();
        setup.addProperty("active", active);
        setup.addProperty("selected_item_id", selectedItemId);
        if (selectedItemName != null)
        {
            setup.addProperty("selected_item_name", selectedItemName);
        }
        else
        {
            setup.add("selected_item_name", JsonNull.INSTANCE);
        }
        setup.addProperty("offer_type", offerType);
        setup.addProperty("selected_slot", selectedSlot);
        setup.addProperty("offer_qty", offerQty);
        setup.addProperty("current_qty", offerQty);
        setup.addProperty("offer_price", offerPrice);
        setup.addProperty("current_price", offerPrice);
        setup.addProperty("guide_price", guidePrice);
        setup.addProperty("total_cost", totalCost);
        addNullable(setup, "choose_item_box", chooseItemBox);
        addNullable(setup, "qty_input_box", qtyInputBox);
        addNullable(setup, "price_input_box", priceInputBox);
        addNullable(setup, "price_plus_5_box", pricePlus5Box);
        addNullable(setup, "price_minus_5_box", priceMinus5Box);
        addNullable(setup, "guide_price_box", guidePriceBox);
        addNullable(setup, "confirm_box", confirmBox);
        addNullable(setup, "back_box", backBox);
        setup.add("controls", controls);
        return setup;
    }

    private static int parseGeSetupPrice(Client client)
    {
        Widget setupPanel = visibleWidget(client, GROUP_GRAND_EXCHANGE, 26);
        if (setupPanel == null)
        {
            return 0;
        }
        Widget[] direct = directSlotChildren(setupPanel);
        if (direct != null && direct.length > 39 && direct[39] != null && !direct[39].isHidden())
        {
            int v = parseCoinsInt(direct[39].getText());
            if (v > 0)
            {
                return v;
            }
        }
        List<Widget> nodes = new ArrayList<>();
        nodes.add(setupPanel);
        nodes.addAll(allWidgetChildren(setupPanel));
        for (Widget w : nodes)
        {
            if (w == null || w.isHidden())
            {
                continue;
            }
            String text = sanitizeText(w.getText());
            if (text.isEmpty())
            {
                continue;
            }
            String lower = text.toLowerCase(Locale.ROOT);
            if (!(lower.contains("coin") || lower.contains("gp")))
            {
                continue;
            }
            if (lower.contains("total") || lower.contains("tax") || lower.contains("fee")
                || lower.contains("guide") || lower.contains("market"))
            {
                continue;
            }
            int v = parseCoinsInt(text);
            if (v > 0)
            {
                return v;
            }
        }
        return 0;
    }

    private static int parseGeGuidePrice(Client client)
    {
        Widget market = visibleWidget(client, GROUP_GRAND_EXCHANGE, 28);
        if (market == null)
        {
            return 0;
        }
        int directVal = parseCoinsInt(market.getText());
        if (directVal > 0)
        {
            return directVal;
        }
        for (Widget child : allWidgetChildren(market))
        {
            if (child == null || child.isHidden())
            {
                continue;
            }
            int v = parseCoinsInt(child.getText());
            if (v > 0)
            {
                return v;
            }
        }
        return 0;
    }

    static int parseCoinsInt(String raw)
    {
        String clean = sanitizeText(raw);
        if (clean.isEmpty())
        {
            return 0;
        }
        StringBuilder digits = new StringBuilder();
        boolean started = false;
        for (int i = 0; i < clean.length(); i++)
        {
            char c = clean.charAt(i);
            if (c >= '0' && c <= '9')
            {
                digits.append(c);
                started = true;
            }
            else if (c == ',' && started)
            {
                // Skip thousands separator inside the numeric token.
            }
            else if (started)
            {
                break;
            }
        }
        if (digits.length() == 0)
        {
            return 0;
        }
        try
        {
            long val = Long.parseLong(digits.toString());
            if (val <= 0L)
            {
                return 0;
            }
            return val > Integer.MAX_VALUE ? Integer.MAX_VALUE : (int) val;
        }
        catch (NumberFormatException ignored)
        {
            return 0;
        }
    }

    private static JsonObject emptyGeSetupObject()
    {
        JsonObject setup = new JsonObject();
        setup.addProperty("active", false);
        setup.addProperty("selected_item_id", 0);
        setup.add("selected_item_name", JsonNull.INSTANCE);
        setup.addProperty("offer_type", "unknown");
        setup.addProperty("selected_slot", 0);
        setup.addProperty("offer_qty", 0);
        setup.addProperty("current_qty", 0);
        setup.addProperty("offer_price", 0);
        setup.addProperty("current_price", 0);
        setup.addProperty("guide_price", 0);
        setup.addProperty("total_cost", 0L);
        setup.add("choose_item_box", JsonNull.INSTANCE);
        setup.add("qty_input_box", JsonNull.INSTANCE);
        setup.add("price_input_box", JsonNull.INSTANCE);
        setup.add("price_plus_5_box", JsonNull.INSTANCE);
        setup.add("price_minus_5_box", JsonNull.INSTANCE);
        setup.add("guide_price_box", JsonNull.INSTANCE);
        setup.add("confirm_box", JsonNull.INSTANCE);
        setup.add("back_box", JsonNull.INSTANCE);
        setup.add("controls", new JsonArray());
        return setup;
    }

    private static JsonArray buildGeSearchResults(Client client)
    {
        JsonArray results = new JsonArray();
        Widget container = visibleWidget(client, ComponentID.CHATBOX_GE_SEARCH_RESULTS);
        if (container == null)
        {
            container = visibleWidget(client, GROUP_CHATBOX, 53);
        }
        if (container == null)
        {
            return results;
        }
        Widget[] children = directSlotChildren(container);
        if (children == null || children.length == 0)
        {
            return results;
        }

        Widget scrollArea = visibleWidget(client, InterfaceID.Chatbox.MES_LAYER_SCROLLAREA);
        if (scrollArea == null)
        {
            scrollArea = visibleWidget(client, GROUP_CHATBOX, 49);
        }
        Rectangle scrollBounds = scrollArea != null ? scrollArea.getBounds() : null;
        boolean checkScrollClip = scrollBounds != null && !scrollBounds.isEmpty();

        int hitIndex = 0;
        for (int i = 0; i < children.length && results.size() < MAX_GE_SEARCH_RESULTS; i++)
        {
            Widget w = children[i];
            if (w == null || w.isHidden())
            {
                continue;
            }
            int itemId = w.getItemId();
            if (itemId <= 0)
            {
                continue;
            }

            // Standard OSRS GE search layout uses 3 dynamic children per hit:
            // [i-2] clickable row box, [i-1] text label, [i] item icon (itemId > 0).
            Rectangle rowRect = w.getBounds();
            if (rowRect != null && rowRect.isEmpty())
            {
                rowRect = null;
            }
            String name = sanitizeText(w.getName());
            if (name.isEmpty())
            {
                name = sanitizeText(w.getText());
            }
            if (i >= 1 && children[i - 1] != null && !children[i - 1].isHidden())
            {
                String prevText = sanitizeText(children[i - 1].getText());
                if (!prevText.isEmpty() && name.isEmpty())
                {
                    name = prevText;
                }
                if (rowRect == null)
                {
                    Rectangle labelRect = children[i - 1].getBounds();
                    if (labelRect != null && !labelRect.isEmpty())
                    {
                        rowRect = labelRect;
                    }
                }
            }
            if (i >= 2 && children[i - 2] != null && !children[i - 2].isHidden())
            {
                Rectangle containerRect = children[i - 2].getBounds();
                if (containerRect != null && !containerRect.isEmpty()
                    && (rowRect == null || containerRect.width >= rowRect.width))
                {
                    rowRect = containerRect;
                }
            }
            if (checkScrollClip)
            {
                if (rowRect == null || rowRect.isEmpty())
                {
                    continue;
                }
                Rectangle clipped = scrollBounds.intersection(rowRect);
                if (clipped.isEmpty() || clipped.width < 4 || clipped.height < 4)
                {
                    continue;
                }
                rowRect = clipped;
            }
            if (name.isEmpty())
            {
                name = resolveItemName(client, itemId);
            }

            JsonObject hit = new JsonObject();
            hit.addProperty("index", hitIndex++);
            hit.addProperty("item_id", itemId);
            hit.addProperty("name", name);
            addNullable(hit, "box", (rowRect != null && !rowRect.isEmpty()) ? rect(rowRect) : null);
            hit.addProperty("visible_in_scroll", true);
            results.add(hit);
        }
        return results;
    }

    private static int countInventoryItem(Client client, int itemId)
    {
        ItemContainer inv = client.getItemContainer(InventoryID.INVENTORY);
        if (inv == null)
        {
            return 0;
        }
        Item[] items = inv.getItems();
        if (items == null)
        {
            return 0;
        }
        long total = 0L;
        for (Item item : items)
        {
            if (item != null && item.getId() == itemId && item.getQuantity() > 0)
            {
                total += item.getQuantity();
            }
        }
        return total > Integer.MAX_VALUE ? Integer.MAX_VALUE : (int) total;
    }

    private static Widget[] directSlotChildren(Widget widget)
    {
        if (widget == null)
        {
            return null;
        }
        Widget[] dyn = widget.getDynamicChildren();
        if (dyn != null && dyn.length > 0)
        {
            return dyn;
        }
        return widget.getChildren();
    }

    private static List<Widget> allWidgetChildren(Widget widget)
    {
        List<Widget> out = new ArrayList<>();
        if (widget == null)
        {
            return out;
        }
        addNonNull(out, widget.getDynamicChildren());
        addNonNull(out, widget.getStaticChildren());
        if (out.isEmpty())
        {
            addNonNull(out, widget.getChildren());
        }
        return out;
    }

    private static void addNonNull(List<Widget> dest, Widget[] src)
    {
        if (src == null)
        {
            return;
        }
        for (Widget w : src)
        {
            if (w != null)
            {
                dest.add(w);
            }
        }
    }

    private static boolean hasActionContainingIgnoreCase(String[] actions, String needle)
    {
        if (actions == null || needle == null)
        {
            return false;
        }
        String lowerNeedle = needle.toLowerCase(Locale.ROOT);
        for (String a : actions)
        {
            if (a != null && sanitizeText(a).toLowerCase(Locale.ROOT).contains(lowerNeedle))
            {
                return true;
            }
        }
        return false;
    }

    private static String firstNonEmptyAction(String[] actions)
    {
        if (actions == null)
        {
            return "";
        }
        for (String a : actions)
        {
            if (a != null)
            {
                String clean = sanitizeText(a);
                if (!clean.isEmpty())
                {
                    return clean;
                }
            }
        }
        return "";
    }

    private static boolean isGeControlLabel(String label)
    {
        if (label == null || label.isEmpty())
        {
            return false;
        }
        String l = label.toLowerCase(Locale.ROOT);
        return l.equals("+1") || l.equals("+10") || l.equals("+100") || l.equals("+1k")
            || l.equals("...") || l.equals("all") || l.equals("-5%") || l.equals("+5%")
            || l.contains("confirm") || l.contains("guide price") || l.contains("choose item")
            || l.equals("enter quantity") || l.equals("enter price")
            || l.equals("back");
    }

    public static JsonObject buildDialogueOnly(Client client)
    {
        return buildDialogueOnly(client, Collections.<JsonObject>emptyList());
    }

    public static JsonObject buildDialogueOnly(Client client, List<JsonObject> recentChat)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.add("dialogue", (loggedIn && client != null) ? buildDialogue(client) : emptyDialogueObject());
        out.add("input_prompt", (loggedIn && client != null) ? buildInputPrompt(client) : emptyInputPromptObject());
        out.add("recent_chat", copyJsonList(lastN(recentChat, 8)));
        return out;
    }

    public static JsonObject buildMenuOnly(Client client, JsonObject lastSelection)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        addNullable(out, "client_pointer", buildClientPointer(client));
        out.add("menu", (loggedIn && client != null) ? buildMenu(client) : emptyMenuObject());
        out.add("last_selection", lastSelection != null ? lastSelection.deepCopy() : JsonNull.INSTANCE);
        return out;
    }

    public static JsonObject buildVarbits(Client client, int[] ids)
    {
        JsonObject out = new JsonObject();
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        JsonObject values = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        if (loggedIn && ids != null)
        {
            for (int id : ids)
            {
                values.addProperty(String.valueOf(id), client.getVarbitValue(id));
            }
        }
        out.add("varbits", values);
        return out;
    }

    public static JsonObject buildVarsOnly(Client client, List<Integer> varbits, List<Integer> varps)
    {
        return buildVarsOnly(client, varbits, varps, null);
    }

    public static JsonObject buildVarsOnly(Client client, List<Integer> varbits, List<Integer> varps, String sessionId)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);
        if (sessionId != null && !sessionId.isEmpty())
        {
            out.addProperty("session_id", sessionId);
        }
        else
        {
            out.add("session_id", JsonNull.INSTANCE);
        }

        JsonObject varbitValues = new JsonObject();
        JsonObject varpValues = new JsonObject();
        if (loggedIn && client != null)
        {
            int remaining = RpcHttpServer.MAX_VARS_PER_QUERY;
            if (varbits != null)
            {
                Set<Integer> seenVarbits = new HashSet<>();
                for (Integer id : varbits)
                {
                    if (remaining <= 0)
                    {
                        break;
                    }
                    if (id == null || id < 0 || !seenVarbits.add(id))
                    {
                        continue;
                    }
                    String key = String.valueOf(id);
                    try
                    {
                        varbitValues.addProperty(key, client.getVarbitValue(id));
                    }
                    catch (RuntimeException ex)
                    {
                        varbitValues.add(key, JsonNull.INSTANCE);
                    }
                    remaining--;
                }
            }
            if (varps != null)
            {
                Set<Integer> seenVarps = new HashSet<>();
                for (Integer id : varps)
                {
                    if (remaining <= 0)
                    {
                        break;
                    }
                    if (id == null || id < 0 || !seenVarps.add(id))
                    {
                        continue;
                    }
                    String key = String.valueOf(id);
                    try
                    {
                        varpValues.addProperty(key, client.getVarpValue(id));
                    }
                    catch (RuntimeException ex)
                    {
                        varpValues.add(key, JsonNull.INSTANCE);
                    }
                    remaining--;
                }
            }
        }
        out.add("varbits", varbitValues);
        out.add("varps", varpValues);
        return out;
    }

    public static JsonObject buildVarbitDiffs(Client client, List<JsonObject> diffs)
    {
        JsonObject out = new JsonObject();
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.add("diffs", copyJsonList(diffs));
        return out;
    }

    public static JsonObject buildSpellsOnly(Client client, int lastAlchTick)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        int tick = client != null ? client.getTickCount() : 0;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", tick);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("spellbook", "standard");
            out.addProperty("magic_level", 0);
            out.addProperty("magic_boosted", 0);
            out.addProperty("magic_tab_open", false);
            out.add("magic_tab_box", JsonNull.INSTANCE);
            out.addProperty("alch_cooldown_ticks", 0);
            out.add("spells", new JsonArray());
            return out;
        }

        out.addProperty("spellbook", decodeSpellbook(readVarbitSafe(client, VARBIT_SPELLBOOK)));
        out.addProperty("magic_level", client.getRealSkillLevel(Skill.MAGIC));
        out.addProperty("magic_boosted", client.getBoostedSkillLevel(Skill.MAGIC));
        out.addProperty("magic_tab_open", readActiveTab(client) == 6);
        JsonObject tabs = buildTabs(client);
        out.add("magic_tab_box", tabs.has("magic") ? tabs.get("magic") : JsonNull.INSTANCE);
        int alchCd = (lastAlchTick >= 0 && tick >= lastAlchTick)
            ? Math.max(0, ALCH_COOLDOWN_DURATION - (tick - lastAlchTick))
            : 0;
        out.addProperty("alch_cooldown_ticks", alchCd);

        JsonArray spells = new JsonArray();
        for (int childId = 0; childId <= 220 && spells.size() < MAX_VISIBLE_SPELLS; childId++)
        {
            Widget w = visibleWidget(client, GROUP_SPELLBOOK, childId);
            if (w == null)
            {
                continue;
            }
            String name = sanitizeText(w.getName());
            if (name.isEmpty())
            {
                continue;
            }
            int widgetId = w.getId() != 0 ? w.getId() : ((GROUP_SPELLBOOK << 16) | childId);
            JsonObject row = new JsonObject();
            row.addProperty("name", name);
            row.addProperty("widget_id", widgetId);
            addNullable(row, "box", widgetBoundsArray(w));
            spells.add(row);
        }
        out.add("spells", spells);
        return out;
    }

    static String decodeSpellbook(int varbitValue)
    {
        switch (varbitValue)
        {
            case 1: return "ancient";
            case 2: return "lunar";
            case 3: return "arceuus";
            default: return "standard";
        }
    }

    public static JsonObject buildPrayerOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("prayer_points", 0);
            out.addProperty("prayer_max", 0);
            out.addProperty("prayer_tab_open", false);
            out.add("prayer_tab_box", JsonNull.INSTANCE);
            out.addProperty("quick_prayer_active", false);
            out.addProperty("quick_prayer_mask", 0);
            out.add("quick_prayers", new JsonArray());
            out.add("quick_prayer_orb_box", JsonNull.INSTANCE);
            out.add("active_prayers", new JsonArray());
            out.add("prayers", new JsonArray());
            return out;
        }

        out.addProperty("prayer_points", client.getBoostedSkillLevel(Skill.PRAYER));
        out.addProperty("prayer_max", client.getRealSkillLevel(Skill.PRAYER));
        out.addProperty("prayer_tab_open", readActiveTab(client) == 5);
        JsonObject tabs = buildTabs(client);
        out.add("prayer_tab_box", tabs.has("prayer") ? tabs.get("prayer") : JsonNull.INSTANCE);
        out.addProperty("quick_prayer_active", readVarbitSafe(client, VARBIT_QUICK_PRAYER_ACTIVE) == 1);
        int quickMask = Math.max(0, readVarbitSafe(client, VARBIT_QUICK_PRAYER_MASK));
        out.addProperty("quick_prayer_mask", quickMask);
        out.add("quick_prayers", decodeQuickPrayers(quickMask));

        Widget quickOrb = visibleWidget(client, ComponentID.MINIMAP_QUICK_PRAYER_ORB);
        if (quickOrb == null)
        {
            quickOrb = visibleWidget(client, GROUP_MINIMAP_ORBS, 19);
        }
        addNullable(out, "quick_prayer_orb_box", widgetBoundsArray(quickOrb));

        Set<String> activeSet = new HashSet<>();
        JsonArray activeArr = new JsonArray();
        for (Prayer p : Prayer.values())
        {
            try
            {
                if (client.isPrayerActive(p))
                {
                    activeSet.add(p.name());
                    activeArr.add(p.name());
                }
            }
            catch (Exception ignored)
            {
                // Defensive guard for minimal mock clients.
            }
        }
        out.add("active_prayers", activeArr);

        JsonArray prayers = new JsonArray();
        for (int childId = 0; childId <= 45; childId++)
        {
            Widget w = visibleWidget(client, GROUP_PRAYER, childId);
            if (w == null)
            {
                continue;
            }
            String name = sanitizeText(w.getName());
            if (name.isEmpty())
            {
                continue;
            }
            String normalizedEnumKey = name.toUpperCase(Locale.ROOT).replaceAll("[^A-Z0-9]+", "_").replaceAll("^_|_$", "");
            JsonObject row = new JsonObject();
            row.addProperty("name", name);
            row.addProperty("active", activeSet.contains(normalizedEnumKey));
            addNullable(row, "box", widgetBoundsArray(w));
            prayers.add(row);
        }
        out.add("prayers", prayers);
        return out;
    }

    // ---- v0.3.12 Batch B helpers (strictly read-only) ----

    static String humanizePrayer(Prayer p)
    {
        String[] parts = p.name().split("_");
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < parts.length; i++)
        {
            if (i > 0) sb.append(' ');
            String w = parts[i].toLowerCase(Locale.ROOT);
            if (!w.isEmpty()) sb.append(Character.toUpperCase(w.charAt(0))).append(w.substring(1));
        }
        return sb.toString();
    }

    static JsonArray decodeQuickPrayers(int mask)
    {
        JsonArray arr = new JsonArray();
        Prayer[] prayers = Prayer.values();
        for (int bit = 0; bit < prayers.length && bit < 31; bit++)
        {
            if ((mask & (1 << bit)) != 0)
            {
                arr.add(humanizePrayer(prayers[bit]));
            }
        }
        return arr;
    }

    static List<String> collectWidgetTexts(Client client, int groupId)
    {
        List<String> lines = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        if (client == null) return lines;
        for (int childId = 0; childId <= 40; childId++)
        {
            Widget root = visibleWidget(client, groupId, childId);
            if (root == null) continue;
            collectTextsRecursive(root, lines, seen, 0);
        }
        return lines;
    }

    private static void collectTextsRecursive(Widget w, List<String> lines, Set<String> seen, int depth)
    {
        if (w == null || depth > 6) return;
        if (!w.isHidden())
        {
            String t = sanitizeText(w.getText());
            if (!t.isEmpty() && seen.add(t)) lines.add(t);
        }
        for (Widget child : allWidgetChildren(w))
        {
            collectTextsRecursive(child, lines, seen, depth + 1);
        }
    }

    private static String joinLines(List<String> lines)
    {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < lines.size(); i++)
        {
            if (i > 0) sb.append(' ');
            sb.append(lines.get(i));
        }
        return sb.toString();
    }

    static JsonArray stringListToArray(List<String> lines)
    {
        JsonArray arr = new JsonArray();
        if (lines != null) for (String s : lines) arr.add(s);
        return arr;
    }

    static boolean isQuestJournalOpen(Client client)
    {
        if (client == null) return false;
        for (int childId = 0; childId <= 10; childId++)
        {
            if (visibleWidget(client, GROUP_QUEST_JOURNAL, childId) != null) return true;
        }
        return false;
    }

    static JsonObject buildQuestsOnly(Client client, String nameFilter, String stateFilter)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);
        JsonArray quests = new JsonArray();
        int total = 0, notStarted = 0, inProgress = 0, finished = 0;
        String nameNeedle = (nameFilter != null && !nameFilter.trim().isEmpty()) ? nameFilter.trim().toLowerCase(Locale.ROOT) : null;
        String stateNeedle = (stateFilter != null && !stateFilter.trim().isEmpty()) ? stateFilter.trim().toUpperCase(Locale.ROOT) : null;
        if (loggedIn && client != null)
        {
            for (Quest q : Quest.values())
            {
                QuestState st = null;
                try { st = q.getState(client); } catch (Exception ignored) { st = null; }
                String stateName = st != null ? st.name() : "NOT_STARTED";
                if ("NOT_STARTED".equals(stateName)) notStarted++;
                else if ("IN_PROGRESS".equals(stateName)) inProgress++;
                else if ("FINISHED".equals(stateName)) finished++;
                total++;
                String qname = q.getName();
                if (nameNeedle != null && (qname == null || !qname.toLowerCase(Locale.ROOT).contains(nameNeedle))) continue;
                if (stateNeedle != null && !stateNeedle.equals(stateName)) continue;
                JsonObject row = new JsonObject();
                row.addProperty("id", q.getId());
                row.addProperty("name", qname != null ? qname : "");
                row.addProperty("state", stateName);
                quests.add(row);
            }
        }
        out.add("quests", quests);
        JsonObject summary = new JsonObject();
        summary.addProperty("total", total);
        summary.addProperty("not_started", notStarted);
        summary.addProperty("in_progress", inProgress);
        summary.addProperty("finished", finished);
        out.add("summary", summary);
        boolean journalOpen = loggedIn && client != null && isQuestJournalOpen(client);
        out.addProperty("quest_journal_open", journalOpen);
        List<String> journalLines = journalOpen ? collectWidgetTexts(client, GROUP_QUEST_JOURNAL) : Collections.<String>emptyList();
        out.add("quest_scroll_lines", stringListToArray(journalLines));
        out.addProperty("quest_journal_title", journalLines.isEmpty() ? "" : journalLines.get(0));
        return out;
    }

    static JsonObject buildConfirmationModal(Client client)
    {
        JsonObject modal = new JsonObject();
        List<String> lines = (client != null) ? collectWidgetTexts(client, GROUP_MESSAGEBOX) : Collections.<String>emptyList();
        boolean open = !lines.isEmpty() && visibleWidget(client, GROUP_MESSAGEBOX, 0) != null
            || (!lines.isEmpty() && visibleWidget(client, GROUP_MESSAGEBOX, 1) != null);
        modal.addProperty("open", open);
        modal.addProperty("widget_group", GROUP_MESSAGEBOX);
        modal.addProperty("modal_text", joinLines(lines));
        modal.add("modal_lines", stringListToArray(lines));
        modal.addProperty("text", joinLines(lines));
        return modal;
    }

    static JsonArray collectAutocastBoxes(Client client)
    {
        JsonArray boxes = new JsonArray();
        if (client == null) return boxes;
        Set<String> seen = new LinkedHashSet<>();
        int combatGroup = InterfaceID.COMBAT_INTERFACE >>> 16;
        int combatChild = InterfaceID.COMBAT_INTERFACE & 0xFFFF;
        List<Widget> candidates = new ArrayList<>();
        Widget root = visibleWidget(client, InterfaceID.COMBAT_INTERFACE);
        if (root != null) candidates.add(root);
        for (int childId = 0; childId <= 60; childId++)
        {
            Widget w = visibleWidget(client, combatGroup, childId);
            if (w != null) candidates.add(w);
        }
        if (combatChild >= 0 && combatChild <= 60)
        {
            Widget w = visibleWidget(client, combatGroup, combatChild);
            if (w != null) candidates.add(w);
        }
        for (Widget cand : candidates)
        {
            List<Widget> nodes = new ArrayList<>();
            nodes.add(cand);
            nodes.addAll(allWidgetChildren(cand));
            for (Widget n : nodes)
            {
                if (n == null || n.isHidden()) continue;
                String combined = (sanitizeText(n.getName()) + " " + sanitizeText(n.getText()) + " " + firstNonEmptyAction(n.getActions())).toLowerCase(Locale.ROOT);
                if (!combined.contains("autocast")) continue;
                JsonArray box = widgetBoundsArray(n);
                if (box == null) continue;
                String key = box.toString();
                if (seen.add(key)) boxes.add(box);
            }
        }
        return boxes;
    }

    static JsonArray collectAutocastPickerSpells(Client client)
    {
        JsonArray spells = new JsonArray();
        if (client == null)
        {
            return spells;
        }
        Set<String> seen = new LinkedHashSet<>();
        for (int childId = 0; childId <= 6; childId++)
        {
            Widget root = visibleWidget(client, GROUP_AUTOCAST_PICKER, childId);
            if (root == null)
            {
                continue;
            }
            List<Widget> nodes = new ArrayList<>();
            nodes.addAll(allWidgetChildren(root));
            if (nodes.isEmpty())
            {
                nodes.add(root);
            }
            for (Widget n : nodes)
            {
                if (n == null || n.isHidden())
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(n);
                if (box == null)
                {
                    continue;
                }
                String name = sanitizeText(n.getName());
                if (name.isEmpty())
                {
                    name = firstNonEmptyAction(n.getActions());
                }
                if (name.isEmpty() || "cancel".equalsIgnoreCase(name))
                {
                    continue;
                }
                String key = name.toLowerCase(Locale.ROOT) + "@" + box.toString();
                if (seen.add(key))
                {
                    JsonObject entry = new JsonObject();
                    entry.addProperty("name", name);
                    entry.add("box", box);
                    spells.add(entry);
                }
            }
        }
        return spells;
    }

    public static JsonObject buildCombatOnly(Client client, List<JsonObject> recentHitsplats)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);
        if (!loggedIn || client == null)
        {
            out.add("combat", buildCombatObject(false, Collections.emptyList(), recentHitsplats, 0, false, null, false, 0, new JsonArray(), new JsonArray()));
        }
        else
        {
            out.add("combat", buildCombat(client, recentHitsplats));
        }
        return out;
    }

    public static JsonObject buildEquipmentOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("equipment_tab_open", false);
            out.add("equipment_tab_box", JsonNull.INSTANCE);
            out.add("equipment", new JsonArray());
            return out;
        }

        out.addProperty("equipment_tab_open", readActiveTab(client) == 4);
        JsonObject tabs = buildTabs(client);
        out.add("equipment_tab_box", tabs.has("equipment") ? tabs.get("equipment") : JsonNull.INSTANCE);
        out.add("equipment", buildEquipment(client));
        return out;
    }

    static JsonArray buildEquipment(Client client)
    {
        JsonArray arr = new JsonArray();
        if (client == null)
        {
            return arr;
        }
        ItemContainer container = client.getItemContainer(InventoryID.EQUIPMENT);
        if (container == null)
        {
            return arr;
        }
        Item[] items = container.getItems();
        if (items == null)
        {
            return arr;
        }

        for (int slot = 0; slot < items.length; slot++)
        {
            Item item = items[slot];
            if (item == null || item.getId() < 0 || item.getQuantity() <= 0)
            {
                continue;
            }
            JsonObject row = new JsonObject();
            row.addProperty("slot", slot);
            row.addProperty("slot_name", equipmentSlotName(slot));
            row.addProperty("id", item.getId());
            row.addProperty("name", resolveItemName(client, item.getId()));
            row.addProperty("qty", item.getQuantity());

            Widget slotWidget = resolveEquipmentSlotWidget(client, slot);
            row.add("actions", extractEquipmentActions(slotWidget));
            addNullable(row, "slot_box", extractEquipmentSlotBox(slotWidget));
            arr.add(row);
        }
        return arr;
    }

    static String equipmentSlotName(int slotIdx)
    {
        for (EquipmentInventorySlot eqSlot : EquipmentInventorySlot.values())
        {
            if (eqSlot.getSlotIdx() == slotIdx)
            {
                return eqSlot.name().toLowerCase(Locale.ROOT);
            }
        }
        return "slot_" + slotIdx;
    }

    private static Widget resolveEquipmentSlotWidget(Client client, int slotIdx)
    {
        int componentId;
        int childId;
        switch (slotIdx)
        {
            case 0:
                componentId = InterfaceID.Wornitems.SLOT0;
                childId = 15;
                break;
            case 1:
                componentId = InterfaceID.Wornitems.SLOT1;
                childId = 16;
                break;
            case 2:
                componentId = InterfaceID.Wornitems.SLOT2;
                childId = 17;
                break;
            case 3:
                componentId = InterfaceID.Wornitems.SLOT3;
                childId = 18;
                break;
            case 4:
                componentId = InterfaceID.Wornitems.SLOT4;
                childId = 19;
                break;
            case 5:
                componentId = InterfaceID.Wornitems.SLOT5;
                childId = 20;
                break;
            case 7:
                componentId = InterfaceID.Wornitems.SLOT7;
                childId = 21;
                break;
            case 9:
                componentId = InterfaceID.Wornitems.SLOT9;
                childId = 22;
                break;
            case 10:
                componentId = InterfaceID.Wornitems.SLOT10;
                childId = 23;
                break;
            case 12:
                componentId = InterfaceID.Wornitems.SLOT12;
                childId = 24;
                break;
            case 13:
                componentId = InterfaceID.Wornitems.SLOT13;
                childId = 25;
                break;
            default:
                return null;
        }
        Widget w = visibleWidget(client, componentId);
        if (w != null)
        {
            return w;
        }
        return visibleWidget(client, GROUP_WORN_ITEMS, childId);
    }

    private static JsonArray extractEquipmentActions(Widget slotWidget)
    {
        JsonArray arr = new JsonArray();
        if (slotWidget == null)
        {
            return arr;
        }
        LinkedHashSet<String> seen = new LinkedHashSet<>();
        collectNonEmptyActions(seen, slotWidget.getActions());
        for (Widget child : allWidgetChildren(slotWidget))
        {
            if (child != null && !child.isHidden())
            {
                collectNonEmptyActions(seen, child.getActions());
            }
        }
        for (String action : seen)
        {
            arr.add(action);
        }
        return arr;
    }

    private static void collectNonEmptyActions(Set<String> dest, String[] actions)
    {
        if (actions == null)
        {
            return;
        }
        for (String raw : actions)
        {
            if (raw != null)
            {
                String clean = sanitizeText(raw);
                if (!clean.isEmpty())
                {
                    dest.add(clean);
                }
            }
        }
    }

    private static JsonArray extractEquipmentSlotBox(Widget slotWidget)
    {
        if (slotWidget == null)
        {
            return null;
        }
        JsonArray box = widgetBoundsArray(slotWidget);
        if (box != null)
        {
            return box;
        }
        for (Widget child : allWidgetChildren(slotWidget))
        {
            if (child != null && !child.isHidden())
            {
                JsonArray childBox = widgetBoundsArray(child);
                if (childBox != null)
                {
                    return childBox;
                }
            }
        }
        return null;
    }

    private static JsonArray buildBankTabs(Client client)
    {
        JsonArray out = new JsonArray();
        Widget tabContainer = visibleWidget(client, GROUP_BANK, 11);
        if (tabContainer == null)
        {
            return out;
        }
        Widget[] children = directSlotChildren(tabContainer);
        List<Widget> nodes = new ArrayList<>();
        if (children != null && children.length > 0)
        {
            Collections.addAll(nodes, children);
        }
        else
        {
            nodes.addAll(allWidgetChildren(tabContainer));
        }
        int tabIdx = 0;
        for (Widget w : nodes)
        {
            if (w == null || w.isHidden())
            {
                continue;
            }
            JsonArray box = widgetBoundsArray(w);
            if (box == null)
            {
                continue;
            }
            String name = sanitizeText(w.getName());
            if (name.isEmpty())
            {
                name = sanitizeText(w.getText());
            }
            if (name.isEmpty())
            {
                name = firstNonEmptyAction(w.getActions());
            }
            if (name.isEmpty())
            {
                name = tabIdx == 0 ? "View all items" : ("Tab " + tabIdx);
            }
            JsonObject row = new JsonObject();
            row.addProperty("index", tabIdx++);
            row.addProperty("name", name);
            row.add("box", box);
            out.add(row);
        }
        return out;
    }

    static boolean isShiftDropEnabled(Client client)
    {
        if (client == null)
        {
            return false;
        }
        return readVarbitSafe(client, VARBIT_SHIFT_DROP_LEGACY) == 1
            || readVarbitSafe(client, VARBIT_SHIFT_DROP_DESKTOP) == 1;
    }

    static JsonObject buildSelectedWidget(Client client)
    {
        if (client == null)
        {
            return emptySelectedWidgetObject();
        }
        boolean selected = false;
        Widget sel = null;
        try
        {
            selected = client.isWidgetSelected();
            if (selected)
            {
                sel = client.getSelectedWidget();
            }
        }
        catch (Exception ignored)
        {
            selected = false;
            sel = null;
        }
        if (!selected || sel == null)
        {
            return emptySelectedWidgetObject();
        }
        int itemId = sel.getItemId();
        int slot = sel.getIndex();
        String name = sanitizeText(sel.getName());
        if (name.isEmpty() && itemId > 0)
        {
            name = resolveItemName(client, itemId);
        }
        JsonObject obj = new JsonObject();
        obj.addProperty("selected", true);
        obj.addProperty("item_id", itemId);
        obj.addProperty("slot", slot);
        if (!name.isEmpty())
        {
            obj.addProperty("name", name);
        }
        else
        {
            obj.add("name", JsonNull.INSTANCE);
        }
        return obj;
    }

    private static JsonObject emptySelectedWidgetObject()
    {
        JsonObject obj = new JsonObject();
        obj.addProperty("selected", false);
        obj.addProperty("item_id", -1);
        obj.addProperty("slot", -1);
        obj.add("name", JsonNull.INSTANCE);
        return obj;
    }

    static boolean isInCutscene(Client client)
    {
        if (client == null || client.getGameState() != GameState.LOGGED_IN)
        {
            return false;
        }
        return readVarbitSafe(client, VARBIT_CUTSCENE_STATUS) == 1;
    }

    public static JsonObject buildPohOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        JsonObject houseBoard = (loggedIn && client != null) ? buildPohHouseBoard(client) : emptyPohHouseBoard();
        JsonObject portalNexus = (loggedIn && client != null) ? buildPohPortalNexus(client) : emptyPohPortalNexus();
        JsonObject jewelleryBox = (loggedIn && client != null) ? buildPohJewelleryBox(client) : emptyPohJewelleryBox();

        String mode = resolvePohMode(houseBoard, portalNexus, jewelleryBox);
        out.addProperty("mode", mode);
        out.add("house_board", houseBoard);
        out.add("portal_nexus", portalNexus);
        out.add("jewellery_box", jewelleryBox);
        return out;
    }

    private static String resolvePohMode(JsonObject houseBoard, JsonObject portalNexus, JsonObject jewelleryBox)
    {
        if (houseBoard != null && houseBoard.has("open") && houseBoard.get("open").getAsBoolean())
        {
            return "house_board";
        }
        if (portalNexus != null && portalNexus.has("open") && portalNexus.get("open").getAsBoolean())
        {
            return "portal_nexus";
        }
        if (jewelleryBox != null && jewelleryBox.has("open") && jewelleryBox.get("open").getAsBoolean())
        {
            return "jewellery_box";
        }
        return "closed";
    }

    private static JsonObject emptyPohHouseBoard()
    {
        JsonObject hb = new JsonObject();
        hb.addProperty("open", false);
        hb.add("visit_last_box", JsonNull.INSTANCE);
        hb.addProperty("scroll_offset", 0);
        hb.add("board_instance_id", JsonNull.INSTANCE);
        hb.add("hosts", new JsonArray());
        return hb;
    }

    private static final class PohNameRow
    {
        final String hostName;
        final Rectangle bounds;

        PohNameRow(String hostName, Rectangle bounds)
        {
            this.hostName = hostName;
            this.bounds = bounds;
        }
    }

    private static boolean hasValidBounds(Widget w)
    {
        if (w == null)
        {
            return false;
        }
        Rectangle r = w.getBounds();
        return r != null && r.width > 0 && r.height > 0;
    }

    private static boolean isRectFullyContained(Rectangle outer, Rectangle inner)
    {
        if (outer == null || inner == null)
        {
            return false;
        }
        return inner.x >= outer.x
            && inner.y >= outer.y
            && (inner.x + inner.width) <= (outer.x + outer.width)
            && (inner.y + inner.height) <= (outer.y + outer.height);
    }

    private static boolean intersectsAnyRect(Rectangle target, List<Rectangle> rects)
    {
        if (target == null || rects == null || rects.isEmpty())
        {
            return false;
        }
        for (Rectangle r : rects)
        {
            if (r != null && target.intersects(r))
            {
                return true;
            }
        }
        return false;
    }

    private static List<Widget> collectVisibleDescendants(Widget root)
    {
        List<Widget> result = new ArrayList<>();
        if (root == null || root.isHidden())
        {
            return result;
        }
        Set<Widget> seen = Collections.newSetFromMap(new IdentityHashMap<>());
        Queue<Widget> queue = new ArrayDeque<>();
        seen.add(root);
        queue.add(root);
        while (!queue.isEmpty())
        {
            Widget cur = queue.poll();
            result.add(cur);
            for (Widget child : allWidgetChildren(cur))
            {
                if (child != null && !child.isHidden() && seen.add(child))
                {
                    queue.add(child);
                }
            }
        }
        return result;
    }

    static Widget[] matchBidirectionalYBand(List<Rectangle> rowBounds, List<Widget> colWidgets)
    {
        int nRows = rowBounds.size();
        Widget[] matched = new Widget[nRows];
        if (nRows == 0 || colWidgets == null || colWidgets.isEmpty())
        {
            return matched;
        }
        int nCols = colWidgets.size();
        int[] rowMatchCount = new int[nRows];
        int[] rowMatchedCol = new int[nRows];
        int[] colMatchCount = new int[nCols];

        for (int i = 0; i < nRows; i++)
        {
            Rectangle nr = rowBounds.get(i);
            if (nr == null)
            {
                continue;
            }
            double minY = nr.y - 4.0;
            double maxY = nr.y + nr.height + 4.0;
            for (int j = 0; j < nCols; j++)
            {
                Widget cw = colWidgets.get(j);
                if (cw == null || cw.isHidden() || !hasValidBounds(cw))
                {
                    continue;
                }
                Rectangle cr = cw.getBounds();
                double cy = cr.y + (cr.height / 2.0);
                if (cy >= minY && cy <= maxY)
                {
                    rowMatchCount[i]++;
                    rowMatchedCol[i] = j;
                    colMatchCount[j]++;
                }
            }
        }

        for (int i = 0; i < nRows; i++)
        {
            if (rowMatchCount[i] == 1 && colMatchCount[rowMatchedCol[i]] == 1)
            {
                matched[i] = colWidgets.get(rowMatchedCol[i]);
            }
        }
        return matched;
    }

    static int decodePohPoolTier(String rawText)
    {
        String text = sanitizeText(rawText).toLowerCase(Locale.ROOT);
        if (text.isEmpty() || "-".equals(text) || "no".equals(text) || "none".equals(text)
            || "n/a".equals(text) || "0".equals(text))
        {
            return 0;
        }
        if (text.contains("ornate"))
        {
            return 5;
        }
        if (text.contains("fancy"))
        {
            return 4;
        }
        if (text.contains("rejuvenation"))
        {
            return 3;
        }
        if (text.contains("revitalisation") || text.contains("revitalization"))
        {
            return 2;
        }
        if (text.contains("restoration"))
        {
            return 1;
        }
        return 0;
    }

    static int decodePohJewelleryBoxTier(String rawText)
    {
        String text = sanitizeText(rawText).toLowerCase(Locale.ROOT);
        if (text.isEmpty() || "-".equals(text) || "no".equals(text) || "none".equals(text)
            || "n/a".equals(text) || "0".equals(text))
        {
            return 0;
        }
        if (text.contains("ornate"))
        {
            return 3;
        }
        if (text.contains("fancy"))
        {
            return 2;
        }
        if (text.contains("basic"))
        {
            return 1;
        }
        return 0;
    }

    private static List<Widget> visibleDirectChildrenWithBounds(Widget col)
    {
        List<Widget> out = new ArrayList<>();
        Widget[] children = directSlotChildren(col);
        if (children == null)
        {
            return out;
        }
        for (Widget w : children)
        {
            if (w != null && !w.isHidden() && hasValidBounds(w))
            {
                out.add(w);
            }
        }
        return out;
    }

    private static Rectangle computePohBoardClipRect(Client client, Widget root, Widget namesCol, Widget buttonsCol)
    {
        Rectangle rootBounds = hasValidBounds(root) ? new Rectangle(root.getBounds()) : null;

        // 1. Prefer scroll container ancestor of namesCol / buttonsCol if parent chain is wired
        Widget ancestor = namesCol != null ? namesCol.getParent() : null;
        if (ancestor == null && buttonsCol != null)
        {
            ancestor = buttonsCol.getParent();
        }
        if (ancestor != null && !ancestor.isHidden() && hasValidBounds(ancestor))
        {
            Rectangle clip = new Rectangle(ancestor.getBounds());
            Widget cur = ancestor.getParent();
            int depth = 0;
            while (cur != null && !cur.isHidden() && depth++ < 8)
            {
                if (hasValidBounds(cur))
                {
                    clip = clip.intersection(cur.getBounds());
                }
                cur = cur.getParent();
            }
            if (rootBounds != null)
            {
                clip = clip.intersection(rootBounds);
            }
            return clip;
        }

        // 2. Fall back to explicit OSRS House Board scroll viewport widgets (52:8 / 52:7)
        for (int scrollChildId : new int[]{8, 7})
        {
            Widget scrollW = visibleWidget(client, GROUP_HOUSE_BOARD, scrollChildId);
            if (scrollW != null && hasValidBounds(scrollW))
            {
                Rectangle clip = new Rectangle(scrollW.getBounds());
                if (rootBounds != null)
                {
                    clip = clip.intersection(rootBounds);
                }
                return clip;
            }
        }

        // 3. Fall back to column vertical viewport combined with horizontal span across names & buttons
        Rectangle namesBounds = hasValidBounds(namesCol) ? namesCol.getBounds() : null;
        Rectangle buttonsBounds = hasValidBounds(buttonsCol) ? buttonsCol.getBounds() : null;
        if (namesBounds != null || buttonsBounds != null)
        {
            int minY;
            int maxY;
            int minX;
            int maxX;
            if (namesBounds != null && buttonsBounds != null)
            {
                minY = Math.max(namesBounds.y, buttonsBounds.y);
                maxY = Math.min(namesBounds.y + namesBounds.height, buttonsBounds.y + buttonsBounds.height);
                minX = Math.min(namesBounds.x, buttonsBounds.x);
                maxX = Math.max(namesBounds.x + namesBounds.width, buttonsBounds.x + buttonsBounds.width);
            }
            else
            {
                Rectangle only = namesBounds != null ? namesBounds : buttonsBounds;
                minY = only.y;
                maxY = only.y + only.height;
                minX = only.x;
                maxX = only.x + only.width;
            }
            if (rootBounds != null)
            {
                minX = Math.min(minX, rootBounds.x);
                maxX = Math.max(maxX, rootBounds.x + rootBounds.width);
            }
            Rectangle clip = new Rectangle(minX, minY, Math.max(0, maxX - minX), Math.max(0, maxY - minY));
            if (rootBounds != null)
            {
                clip = clip.intersection(rootBounds);
            }
            return clip;
        }

        return rootBounds;
    }

    private static int computePohBoardScrollOffset(Client client, Widget root, Widget namesCol, Widget buttonsCol)
    {
        Widget[] candidates = new Widget[]{
            namesCol != null ? namesCol.getParent() : null,
            buttonsCol != null ? buttonsCol.getParent() : null,
            visibleWidget(client, GROUP_HOUSE_BOARD, 8),
            visibleWidget(client, GROUP_HOUSE_BOARD, 7),
            namesCol,
            buttonsCol,
            root
        };
        for (Widget w : candidates)
        {
            if (w != null && !w.isHidden() && w.getScrollY() > 0)
            {
                return w.getScrollY();
            }
        }
        for (Widget w : candidates)
        {
            if (w != null && !w.isHidden() && w.getScrollHeight() > 0)
            {
                return Math.max(0, w.getScrollY());
            }
        }
        return 0;
    }

    private static String computePohBoardInstanceId(int world, String digestPayload)
    {
        String raw = "hb|" + world + "|" + digestPayload;
        try
        {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(raw.getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder(12);
            for (int i = 0; i < 6; i++)
            {
                int b = digest[i] & 0xFF;
                if (b < 16)
                {
                    hex.append('0');
                }
                hex.append(Integer.toHexString(b));
            }
            return hex.toString();
        }
        catch (NoSuchAlgorithmException e)
        {
            return String.format(Locale.ROOT, "%012x", raw.hashCode() & 0xFFFFFFFFFFFFL);
        }
    }

    private static JsonObject buildPohHouseBoard(Client client)
    {
        Widget root = visibleWidget(client, GROUP_HOUSE_BOARD, 0);
        Widget namesCol = visibleWidget(client, GROUP_HOUSE_BOARD, 9);
        Widget buttonsCol = visibleWidget(client, GROUP_HOUSE_BOARD, 19);
        boolean open = root != null || namesCol != null || buttonsCol != null;
        if (!open)
        {
            return emptyPohHouseBoard();
        }

        // Collect footer control bounds (Refresh, Refresh Data, Visit-Last) while avoiding host-name/feature columns
        JsonArray visitLastBox = null;
        List<Rectangle> footerRects = new ArrayList<>();
        for (int childId = 0; childId <= 40; childId++)
        {
            if (childId == 9 || childId == 13 || childId == 14 || childId == 15 || childId == 16)
            {
                continue;
            }
            Widget w = visibleWidget(client, GROUP_HOUSE_BOARD, childId);
            if (w == null)
            {
                continue;
            }
            for (Widget node : collectVisibleDescendants(w))
            {
                if (!hasValidBounds(node))
                {
                    continue;
                }
                boolean isVisitLast = widgetMatchesNeedle(node, "visit-last")
                    || widgetMatchesNeedle(node, "visit last")
                    || widgetMatchesNeedle(node, "last visited");
                boolean isRefresh = widgetMatchesNeedle(node, "refresh data")
                    || widgetMatchesNeedle(node, "refresh");
                if (isVisitLast)
                {
                    Rectangle r = node.getBounds();
                    footerRects.add(new Rectangle(r));
                    if (visitLastBox == null)
                    {
                        visitLastBox = rect(r);
                    }
                }
                else if (isRefresh)
                {
                    footerRects.add(new Rectangle(node.getBounds()));
                }
            }
        }

        Rectangle clipRect = computePohBoardClipRect(client, root, namesCol, buttonsCol);
        int scrollOffset = computePohBoardScrollOffset(client, root, namesCol, buttonsCol);

        // Collect all non-hidden host names (52:9) BEFORE viewport clipping
        List<PohNameRow> nameRows = new ArrayList<>();
        List<Rectangle> nameBounds = new ArrayList<>();
        Widget[] nameChildren = directSlotChildren(namesCol);
        if (nameChildren != null)
        {
            for (Widget nw : nameChildren)
            {
                if (nameRows.size() >= MAX_POH_HOSTS)
                {
                    break;
                }
                if (nw == null || nw.isHidden() || !hasValidBounds(nw))
                {
                    continue;
                }
                String hostName = sanitizeText(nw.getText());
                if (hostName.isEmpty())
                {
                    hostName = sanitizeText(nw.getName());
                }
                if (hostName.isEmpty())
                {
                    continue;
                }
                Rectangle nr = new Rectangle(nw.getBounds());
                nameRows.add(new PohNameRow(hostName, nr));
                nameBounds.add(nr);
            }
        }

        // Collect all non-hidden Enter buttons (52:19): action contains "enter", NOT "refresh", no Refresh/Visit-Last overlap
        List<Widget> enterButtons = new ArrayList<>();
        Widget[] btnChildren = directSlotChildren(buttonsCol);
        if (btnChildren != null)
        {
            for (Widget bw : btnChildren)
            {
                if (bw == null || bw.isHidden() || !hasValidBounds(bw))
                {
                    continue;
                }
                if (!hasActionContainingIgnoreCase(bw.getActions(), "enter"))
                {
                    continue;
                }
                if (hasActionContainingIgnoreCase(bw.getActions(), "refresh") || widgetMatchesNeedle(bw, "refresh"))
                {
                    continue;
                }
                if (intersectsAnyRect(bw.getBounds(), footerRects))
                {
                    continue;
                }
                enterButtons.add(bw);
            }
        }

        // Bidirectional 1-to-1 Y-band matching for Enter buttons and feature columns (52:13..16)
        Widget[] matchedEnters = matchBidirectionalYBand(nameBounds, enterButtons);
        Widget[] matchedAltars = matchBidirectionalYBand(nameBounds, visibleDirectChildrenWithBounds(visibleWidget(client, GROUP_HOUSE_BOARD, 13)));
        Widget[] matchedNexuses = matchBidirectionalYBand(nameBounds, visibleDirectChildrenWithBounds(visibleWidget(client, GROUP_HOUSE_BOARD, 14)));
        Widget[] matchedJboxes = matchBidirectionalYBand(nameBounds, visibleDirectChildrenWithBounds(visibleWidget(client, GROUP_HOUSE_BOARD, 15)));
        Widget[] matchedPools = matchBidirectionalYBand(nameBounds, visibleDirectChildrenWithBounds(visibleWidget(client, GROUP_HOUSE_BOARD, 16)));

        JsonArray hosts = new JsonArray();
        StringBuilder boardDigest = new StringBuilder();
        for (int i = 0; i < nameRows.size(); i++)
        {
            PohNameRow nr = nameRows.get(i);
            boolean hasAltar = pohFeatureWidgetPresent(matchedAltars[i]);
            boolean hasNexus = pohFeatureWidgetPresent(matchedNexuses[i]);
            String jboxText = matchedJboxes[i] != null ? sanitizeText(matchedJboxes[i].getText()) : "";
            int jboxTier = decodePohJewelleryBoxTier(jboxText);
            String poolText = matchedPools[i] != null ? sanitizeText(matchedPools[i].getText()) : "";
            int poolTier = decodePohPoolTier(poolText);

            Widget matchedBtn = matchedEnters[i];
            String enterBoxReason;
            boolean needsScroll;
            JsonArray enterBox;
            if (matchedBtn == null)
            {
                enterBoxReason = "ambiguous";
                needsScroll = false;
                enterBox = null;
            }
            else
            {
                Rectangle btnRect = matchedBtn.getBounds();
                boolean insideClip = clipRect == null
                    || (!clipRect.isEmpty() && isRectFullyContained(clipRect, nr.bounds) && isRectFullyContained(clipRect, btnRect));
                if (!insideClip)
                {
                    enterBoxReason = "scrolled";
                    needsScroll = true;
                    enterBox = null;
                }
                else
                {
                    enterBoxReason = "ok";
                    needsScroll = false;
                    enterBox = rect(btnRect);
                }
            }

            JsonObject row = new JsonObject();
            row.addProperty("index", i);
            row.addProperty("host_name", nr.hostName);
            row.addProperty("gilded_altar", hasAltar);
            row.addProperty("nexus", hasNexus);
            row.addProperty("jewellery_box", jboxTier > 0);
            row.addProperty("jewellery_box_text", jboxText);
            row.addProperty("jewellery_box_tier", jboxTier);
            row.addProperty("pool", poolTier > 0);
            row.addProperty("pool_text", poolText);
            row.addProperty("pool_tier", poolTier);
            addNullable(row, "enter_box", enterBox);
            row.addProperty("enter_box_reason", enterBoxReason);
            row.addProperty("needs_scroll", needsScroll);
            hosts.add(row);

            if (boardDigest.length() > 0)
            {
                boardDigest.append('\n');
            }
            boardDigest.append(nr.hostName).append('|')
                .append(hasAltar ? 1 : 0).append('|')
                .append(hasNexus ? 1 : 0).append('|')
                .append(jboxTier).append('|')
                .append(poolTier);
        }

        JsonObject hb = new JsonObject();
        hb.addProperty("open", true);
        addNullable(hb, "visit_last_box", visitLastBox);
        hb.addProperty("scroll_offset", scrollOffset);
        hb.addProperty("board_instance_id", computePohBoardInstanceId(client.getWorld(), boardDigest.toString()));
        hb.add("hosts", hosts);
        return hb;
    }

    private static boolean pohFeatureWidgetPresent(Widget w)
    {
        if (w == null || w.isHidden())
        {
            return false;
        }
        String text = sanitizeText(w.getText()).toLowerCase(Locale.ROOT);
        if (!text.isEmpty())
        {
            return !("-".equals(text) || "no".equals(text) || "none".equals(text) || "n/a".equals(text) || "0".equals(text));
        }
        return w.getSpriteId() > 0;
    }

    private static JsonObject emptyPohPortalNexus()
    {
        JsonObject pn = new JsonObject();
        pn.addProperty("open", false);
        pn.add("entries", new JsonArray());
        return pn;
    }

    private static JsonObject buildPohPortalNexus(Client client)
    {
        Widget root = visibleWidget(client, GROUP_PORTAL_NEXUS, 0);
        Widget textCol = visibleWidget(client, GROUP_PORTAL_NEXUS, 12);
        Widget rowsCol = visibleWidget(client, GROUP_PORTAL_NEXUS, 13);
        boolean open = root != null || textCol != null || rowsCol != null;
        if (!open)
        {
            return emptyPohPortalNexus();
        }

        JsonArray entries = new JsonArray();
        Set<String> seen = new HashSet<>();

        int[] scanChildren = new int[]{12, 13, 17, 11, 10, 6};
        for (int childId : scanChildren)
        {
            Widget panel = visibleWidget(client, GROUP_PORTAL_NEXUS, childId);
            if (panel == null)
            {
                continue;
            }
            for (Widget child : allWidgetChildren(panel))
            {
                if (child == null || child.isHidden())
                {
                    continue;
                }
                String raw = sanitizeText(child.getText());
                if (raw.isEmpty())
                {
                    raw = sanitizeText(child.getName());
                }
                if (raw.isEmpty())
                {
                    continue;
                }
                String lower = raw.toLowerCase(Locale.ROOT);
                if (lower.equals("portal nexus") || lower.equals("teleport menu") || lower.equals("close"))
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(child);
                if (box == null)
                {
                    continue;
                }
                String[] parsed = splitHotkeyLabel(raw);
                String dedupeKey = parsed[0] + "|" + parsed[1].toLowerCase(Locale.ROOT);
                if (!seen.add(dedupeKey))
                {
                    continue;
                }
                JsonObject row = new JsonObject();
                row.addProperty("key", parsed[0]);
                row.addProperty("label", parsed[1]);
                row.add("box", box);
                entries.add(row);
            }
        }

        JsonObject pn = new JsonObject();
        pn.addProperty("open", true);
        pn.add("entries", entries);
        return pn;
    }

    private static JsonObject emptyPohJewelleryBox()
    {
        JsonObject jb = new JsonObject();
        jb.addProperty("open", false);
        jb.add("entries", new JsonArray());
        return jb;
    }

    private static JsonObject buildPohJewelleryBox(Client client)
    {
        Widget root = visibleWidget(client, GROUP_JEWELLERY_BOX, 0);
        Widget col2 = visibleWidget(client, GROUP_JEWELLERY_BOX, 2);
        Widget col7 = visibleWidget(client, GROUP_JEWELLERY_BOX, 7);
        boolean open = root != null || col2 != null || col7 != null;
        if (!open)
        {
            return emptyPohJewelleryBox();
        }

        String[] defaultCategories = new String[]{
            "", "", "Ring of Dueling", "Games Necklace", "Combat Bracelet",
            "Skills Necklace", "Ring of Wealth", "Amulet of Glory"
        };

        JsonArray entries = new JsonArray();
        Set<String> seen = new HashSet<>();
        for (int childId = 2; childId <= 15; childId++)
        {
            Widget col = visibleWidget(client, GROUP_JEWELLERY_BOX, childId);
            if (col == null)
            {
                continue;
            }
            String category = (childId < defaultCategories.length) ? defaultCategories[childId] : "";
            List<Widget> children = allWidgetChildren(col);
            for (int i = 0; i < children.size(); i++)
            {
                Widget child = children.get(i);
                if (child == null || child.isHidden())
                {
                    continue;
                }
                String raw = sanitizeText(child.getText());
                if (raw.isEmpty())
                {
                    raw = sanitizeText(child.getName());
                }
                if (raw.isEmpty())
                {
                    continue;
                }
                if (i == 0 && !raw.contains(":") && firstNonEmptyAction(child.getActions()).isEmpty())
                {
                    category = raw;
                    continue;
                }
                JsonArray box = widgetBoundsArray(child);
                if (box == null)
                {
                    continue;
                }
                String[] parsed = splitHotkeyLabel(raw);
                String dedupeKey = parsed[0] + "|" + parsed[1].toLowerCase(Locale.ROOT);
                if (!seen.add(dedupeKey))
                {
                    continue;
                }
                JsonObject row = new JsonObject();
                row.addProperty("key", parsed[0]);
                row.addProperty("label", parsed[1]);
                row.addProperty("category", category);
                row.add("box", box);
                entries.add(row);
            }
        }

        JsonObject jb = new JsonObject();
        jb.addProperty("open", true);
        jb.add("entries", entries);
        return jb;
    }

    static String[] splitHotkeyLabel(String raw)
    {
        if (raw == null)
        {
            return new String[]{"", ""};
        }
        String trimmed = raw.trim();
        if (trimmed.length() >= 3)
        {
            char first = trimmed.charAt(0);
            char second = trimmed.charAt(1);
            if (Character.isLetterOrDigit(first) && (second == ':' || second == '.' || second == ')' || second == '-'))
            {
                String rest = trimmed.substring(2).trim();
                if (!rest.isEmpty())
                {
                    return new String[]{String.valueOf(first), rest};
                }
            }
            if (Character.isLetterOrDigit(first) && second == ' ' && trimmed.length() >= 4
                && (trimmed.charAt(2) == '-' || trimmed.charAt(2) == ':'))
            {
                String rest = trimmed.substring(3).trim();
                if (!rest.isEmpty())
                {
                    return new String[]{String.valueOf(first), rest};
                }
            }
        }
        return new String[]{"", trimmed};
    }

    public static JsonObject buildUiModalsOnly(Client client, Integer worldFilter)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("in_cutscene", false);
            out.add("quest_scroll", emptyQuestScrollObject());
            out.add("welcome_screen", client != null ? buildWelcomeScreen(client) : emptyWelcomeScreenObject());
            out.add("world_switcher", emptyWorldSwitcherObject(client != null ? client.getWorld() : 0));
            out.addProperty("modal_text", "");
            out.add("modal_lines", new JsonArray());
            out.add("confirmation_modal", buildConfirmationModal(client));
            return out;
        }

        out.addProperty("in_cutscene", isInCutscene(client));
        out.add("quest_scroll", buildQuestScroll(client));
        out.add("welcome_screen", buildWelcomeScreen(client));
        out.add("world_switcher", buildWorldSwitcher(client, worldFilter));
        {
            JsonObject modal = buildConfirmationModal(client);
            out.addProperty("modal_text", modal.get("modal_text").getAsString());
            out.add("modal_lines", modal.getAsJsonArray("modal_lines"));
            out.add("confirmation_modal", modal);
        }
        return out;
    }

    static JsonObject buildCompactUiModals(Client client)
    {
        JsonObject compact = new JsonObject();
        if (client == null || client.getGameState() != GameState.LOGGED_IN)
        {
            compact.addProperty("in_cutscene", false);
            compact.addProperty("quest_scroll_open", false);
            compact.addProperty("welcome_open", client != null && buildWelcomeScreen(client).get("open").getAsBoolean());
            compact.addProperty("world_switcher_open", false);
            compact.addProperty("poh_mode", "closed");
            return compact;
        }
        compact.addProperty("in_cutscene", isInCutscene(client));
        compact.addProperty("quest_scroll_open", isQuestScrollOpen(client));
        compact.addProperty("welcome_open", buildWelcomeScreen(client).get("open").getAsBoolean());
        compact.addProperty("world_switcher_open", isWorldSwitcherOpen(client));
        compact.addProperty("poh_mode", detectPohModeFast(client));
        return compact;
    }

    private static String detectPohModeFast(Client client)
    {
        if (visibleWidget(client, GROUP_HOUSE_BOARD, 0) != null
            || visibleWidget(client, GROUP_HOUSE_BOARD, 9) != null
            || visibleWidget(client, GROUP_HOUSE_BOARD, 19) != null)
        {
            return "house_board";
        }
        if (visibleWidget(client, GROUP_PORTAL_NEXUS, 0) != null
            || visibleWidget(client, GROUP_PORTAL_NEXUS, 12) != null
            || visibleWidget(client, GROUP_PORTAL_NEXUS, 13) != null)
        {
            return "portal_nexus";
        }
        if (visibleWidget(client, GROUP_JEWELLERY_BOX, 0) != null
            || visibleWidget(client, GROUP_JEWELLERY_BOX, 2) != null
            || visibleWidget(client, GROUP_JEWELLERY_BOX, 7) != null)
        {
            return "jewellery_box";
        }
        return "closed";
    }

    private static boolean isQuestScrollOpen(Client client)
    {
        return visibleWidget(client, GROUP_QUEST_SCROLL, 0) != null
            || visibleWidget(client, GROUP_QUEST_SCROLL, 4) != null
            || visibleWidget(client, GROUP_QUEST_SCROLL, 16) != null;
    }

    private static JsonObject emptyQuestScrollObject()
    {
        JsonObject qs = new JsonObject();
        qs.addProperty("open", false);
        qs.addProperty("title", "");
        qs.add("close_box", JsonNull.INSTANCE);
        qs.add("quest_scroll_lines", new JsonArray());
        qs.addProperty("quest_journal_open", false);
        return qs;
    }

    private static JsonObject buildQuestScroll(Client client)
    {
        if (!isQuestScrollOpen(client))
        {
            return emptyQuestScrollObject();
        }
        Widget titleWidget = visibleWidget(client, GROUP_QUEST_SCROLL, 4);
        String title = titleWidget != null ? sanitizeText(titleWidget.getText()) : "";
        JsonArray closeBox = null;
        Widget closeBtn = visibleWidget(client, GROUP_QUEST_SCROLL, 16);
        if (closeBtn != null)
        {
            closeBox = widgetBoundsArray(closeBtn);
        }
        if (closeBox == null)
        {
            for (int childId = 0; childId <= 20; childId++)
            {
                Widget w = visibleWidget(client, GROUP_QUEST_SCROLL, childId);
                if (w != null && widgetMatchesNeedle(w, "close"))
                {
                    closeBox = widgetBoundsArray(w);
                    if (closeBox != null)
                    {
                        break;
                    }
                }
            }
        }
        JsonObject qs = new JsonObject();
        qs.addProperty("open", true);
        qs.addProperty("title", title);
        addNullable(qs, "close_box", closeBox);
        boolean journalOpen = isQuestJournalOpen(client);
        List<String> journalLines = journalOpen ? collectWidgetTexts(client, GROUP_QUEST_JOURNAL) : Collections.<String>emptyList();
        if (journalLines.isEmpty())
        {
            journalLines = collectWidgetTexts(client, GROUP_QUEST_SCROLL);
        }
        qs.add("quest_scroll_lines", stringListToArray(journalLines));
        qs.addProperty("quest_journal_open", journalOpen);
        qs.addProperty("quest_journal_title", journalLines.isEmpty() ? title : journalLines.get(0));
        return qs;
    }

    private static JsonObject emptyWelcomeScreenObject()
    {
        JsonObject ws = new JsonObject();
        ws.addProperty("open", false);
        ws.add("play_box", JsonNull.INSTANCE);
        return ws;
    }

    private static JsonObject buildWelcomeScreen(Client client)
    {
        Widget play78 = visibleWidget(client, GROUP_WELCOME_SCREEN, 78);
        Widget play72 = visibleWidget(client, InterfaceID.WelcomeScreen.PLAY);
        if (play72 == null)
        {
            play72 = visibleWidget(client, GROUP_WELCOME_SCREEN, 72);
        }
        Widget clickText77 = visibleWidget(client, GROUP_WELCOME_SCREEN, 77);
        Widget root = visibleWidget(client, GROUP_WELCOME_SCREEN, 0);

        boolean open = play78 != null || play72 != null || clickText77 != null || root != null;
        if (!open)
        {
            return emptyWelcomeScreenObject();
        }

        JsonArray playBox = widgetBoundsArray(play78);
        if (playBox == null)
        {
            playBox = widgetBoundsArray(play72);
        }
        if (playBox == null)
        {
            playBox = widgetBoundsArray(clickText77);
        }
        if (playBox == null)
        {
            for (int childId = 0; childId <= 90 && playBox == null; childId++)
            {
                Widget w = visibleWidget(client, GROUP_WELCOME_SCREEN, childId);
                if (w == null)
                {
                    continue;
                }
                if (widgetMatchesNeedle(w, "play"))
                {
                    playBox = widgetBoundsArray(w);
                }
            }
        }
        JsonObject ws = new JsonObject();
        ws.addProperty("open", true);
        addNullable(ws, "play_box", playBox);
        return ws;
    }

    private static boolean isWorldSwitcherOpen(Client client)
    {
        return visibleWidget(client, GROUP_WORLD_SWITCHER, 0) != null
            || visibleWidget(client, GROUP_WORLD_SWITCHER, 18) != null;
    }

    private static JsonObject emptyWorldSwitcherObject(int currentWorld)
    {
        JsonObject ws = new JsonObject();
        ws.addProperty("open", false);
        ws.addProperty("current_world", currentWorld);
        ws.add("worlds", new JsonArray());
        return ws;
    }

    private static JsonObject buildWorldSwitcher(Client client, Integer worldFilter)
    {
        int currentWorld = client.getWorld();
        if (!isWorldSwitcherOpen(client))
        {
            return emptyWorldSwitcherObject(currentWorld);
        }

        Map<Integer, World> worldMap = new HashMap<>();
        World[] worldList = null;
        try
        {
            worldList = client.getWorldList();
        }
        catch (Exception ignored)
        {
            worldList = null;
        }
        if (worldList != null)
        {
            for (World w : worldList)
            {
                if (w != null && w.getId() > 0)
                {
                    worldMap.put(w.getId(), w);
                }
            }
        }

        Widget scrollArea = visibleWidget(client, InterfaceID.Worldswitcher.SCROLLAREA);
        if (scrollArea == null)
        {
            scrollArea = visibleWidget(client, GROUP_WORLD_SWITCHER, 17);
        }
        Rectangle scrollBounds = scrollArea != null ? scrollArea.getBounds() : null;
        boolean checkClip = scrollBounds != null && !scrollBounds.isEmpty();

        Widget buttons = visibleWidget(client, InterfaceID.Worldswitcher.BUTTONS);
        if (buttons == null)
        {
            buttons = visibleWidget(client, GROUP_WORLD_SWITCHER, 18);
        }
        JsonArray worlds = new JsonArray();
        if (buttons != null)
        {
            Widget[] children = directSlotChildren(buttons);
            if (children != null && children.length > 0)
            {
                Set<Integer> seenWorlds = new HashSet<>();
                for (int i = 0; i < children.length && worlds.size() < MAX_WORLD_SWITCHER_ROWS; i++)
                {
                    Widget rowWidget = children[i];
                    if (rowWidget == null || rowWidget.isHidden())
                    {
                        continue;
                    }
                    int worldNum = -1;
                    Rectangle rowRect = rowWidget.getBounds();

                    // Case A: OSRS stride-6 layout ([6k] switch button, [6k+1] star, [6k+2] world#, [6k+3] flag, [6k+4] players, [6k+5] activity)
                    if (hasActionContainingIgnoreCase(rowWidget.getActions(), "switch")
                        && i + 2 < children.length && children[i + 2] != null)
                    {
                        int parsedWorld = parseCoinsInt(children[i + 2].getText());
                        if (parsedWorld >= 300 && parsedWorld <= 999)
                        {
                            worldNum = parsedWorld;
                            i += 5;
                        }
                    }

                    // Case B: Flat row widget (name/text holds "330" or "World 330 - House Party")
                    if (worldNum < 0)
                    {
                        String rowName = sanitizeText(rowWidget.getName());
                        String rowText = sanitizeText(rowWidget.getText());
                        String combined = !rowName.isEmpty() ? rowName : rowText;
                        int parsed = parseCoinsInt(combined);
                        if (parsed >= 300 && parsed <= 999
                            && (hasActionContainingIgnoreCase(rowWidget.getActions(), "switch") || !combined.isEmpty()))
                        {
                            worldNum = parsed;
                        }
                    }

                    if (worldNum < 0 || !seenWorlds.add(worldNum))
                    {
                        continue;
                    }
                    if (worldFilter != null && worldNum != worldFilter.intValue())
                    {
                        continue;
                    }
                    if (rowRect == null || rowRect.isEmpty())
                    {
                        continue;
                    }
                    if (checkClip)
                    {
                        Rectangle clipped = scrollBounds.intersection(rowRect);
                        if (clipped.isEmpty() || clipped.width < 4 || clipped.height < 4)
                        {
                            continue;
                        }
                        rowRect = clipped;
                    }

                    JsonObject row = new JsonObject();
                    row.addProperty("world", worldNum);
                    World apiWorld = worldMap.get(worldNum);
                    EnumSet<WorldType> types = apiWorld != null ? apiWorld.getTypes() : null;
                    if (apiWorld != null && types != null)
                    {
                        List<String> typeNames = new ArrayList<>();
                        boolean isMembers = false;
                        for (WorldType wt : types)
                        {
                            if (wt != null)
                            {
                                typeNames.add(wt.name());
                                if (wt == WorldType.MEMBERS)
                                {
                                    isMembers = true;
                                }
                            }
                        }
                        Collections.sort(typeNames);
                        row.addProperty("members", isMembers);
                        int playerCount = apiWorld.getPlayerCount();
                        if (playerCount >= 0)
                        {
                            row.addProperty("players", playerCount);
                        }
                        else
                        {
                            row.add("players", JsonNull.INSTANCE);
                        }
                        row.addProperty("activity", sanitizeText(apiWorld.getActivity()));
                        row.add("world_types", stringListToArray(typeNames));
                        row.addProperty("metadata_source", "world_list");
                    }
                    else
                    {
                        row.add("members", JsonNull.INSTANCE);
                        row.add("players", JsonNull.INSTANCE);
                        row.add("activity", JsonNull.INSTANCE);
                        row.add("world_types", new JsonArray());
                        row.addProperty("metadata_source", "unknown");
                    }
                    row.add("box", rect(rowRect));
                    worlds.add(row);
                }
            }
        }

        JsonObject ws = new JsonObject();
        ws.addProperty("open", true);
        ws.addProperty("current_world", currentWorld);
        ws.add("worlds", worlds);
        return ws;
    }

    private static final String[] FAIRY_LEFT_LETTERS = new String[]{"A", "D", "C", "B"};
    private static final String[] FAIRY_MIDDLE_LETTERS = new String[]{"I", "L", "K", "J"};
    private static final String[] FAIRY_RIGHT_LETTERS = new String[]{"P", "S", "R", "Q"};

    static String decodeFairyRingLeft(int raw)
    {
        return FAIRY_LEFT_LETTERS[Math.floorMod(raw, 4)];
    }

    static String decodeFairyRingMiddle(int raw)
    {
        return FAIRY_MIDDLE_LETTERS[Math.floorMod(raw, 4)];
    }

    static String decodeFairyRingRight(int raw)
    {
        return FAIRY_RIGHT_LETTERS[Math.floorMod(raw, 4)];
    }

    public static JsonObject buildTravelUiOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        JsonObject fairyRing = (loggedIn && client != null) ? buildFairyRingUi(client) : emptyFairyRingUi();
        JsonObject spiritTree = (loggedIn && client != null) ? buildSpiritTreeUi(client) : emptySpiritTreeUi();
        JsonObject glider = (loggedIn && client != null) ? buildGliderUi(client) : emptyGliderUi();
        JsonObject charter = (loggedIn && client != null) ? buildCharterUi(client) : emptyCharterUi();
        JsonObject minigameTab = (loggedIn && client != null) ? buildMinigameTabUi(client) : emptyMinigameTabUi();

        String activeUi = "none";
        if (fairyRing.get("open").getAsBoolean())
        {
            activeUi = "fairy_ring";
        }
        else if (spiritTree.get("open").getAsBoolean())
        {
            activeUi = "spirit_tree";
        }
        else if (glider.get("open").getAsBoolean())
        {
            activeUi = "glider";
        }
        else if (charter.get("open").getAsBoolean())
        {
            activeUi = "charter";
        }
        else if (minigameTab.get("open").getAsBoolean())
        {
            activeUi = "minigame_tab";
        }

        out.addProperty("active_ui", activeUi);
        out.add("fairy_ring", fairyRing);
        out.add("spirit_tree", spiritTree);
        out.add("glider", glider);
        out.add("charter", charter);
        out.add("minigame_tab", minigameTab);
        return out;
    }

    private static JsonObject emptyFairyRingUi()
    {
        JsonObject fr = new JsonObject();
        fr.addProperty("open", false);
        fr.addProperty("current_code", "AIP");
        JsonObject dials = new JsonObject();
        dials.add("left", buildFairyDialObj(VARBIT_FAIRY_RING_LEFT, 0, "A", null, null));
        dials.add("middle", buildFairyDialObj(VARBIT_FAIRY_RING_MIDDLE, 0, "I", null, null));
        dials.add("right", buildFairyDialObj(VARBIT_FAIRY_RING_RIGHT, 0, "P", null, null));
        fr.add("dials", dials);
        fr.add("confirm_box", JsonNull.INSTANCE);
        fr.addProperty("travel_log_open", false);
        fr.add("travel_log_entries", new JsonArray());
        return fr;
    }

    private static JsonObject buildFairyDialObj(
        int varbit,
        int raw,
        String letter,
        JsonArray cwBox,
        JsonArray ccwBox)
    {
        JsonObject d = new JsonObject();
        d.addProperty("varbit", varbit);
        d.addProperty("raw", Math.floorMod(raw, 4));
        d.addProperty("letter", letter);
        addNullable(d, "cw_box", cwBox);
        addNullable(d, "ccw_box", ccwBox);
        return d;
    }

    private static Widget visibleFairyWidget(Client client, int componentId, int childId)
    {
        Widget w = visibleWidget(client, componentId);
        return w != null ? w : visibleWidget(client, GROUP_FAIRY_RING, childId);
    }

    private static JsonObject buildFairyRingUi(Client client)
    {
        int rawLeft = Math.floorMod(readVarbitSafe(client, VARBIT_FAIRY_RING_LEFT), 4);
        int rawMid = Math.floorMod(readVarbitSafe(client, VARBIT_FAIRY_RING_MIDDLE), 4);
        int rawRight = Math.floorMod(readVarbitSafe(client, VARBIT_FAIRY_RING_RIGHT), 4);
        String leftL = decodeFairyRingLeft(rawLeft);
        String midL = decodeFairyRingMiddle(rawMid);
        String rightL = decodeFairyRingRight(rawRight);
        String code = leftL + midL + rightL;

        Widget confirmW = visibleFairyWidget(client, InterfaceID.Fairyrings.CONFIRM, 26);
        Widget cw1 = visibleFairyWidget(client, InterfaceID.Fairyrings._1_CLOCKWISE, 19);
        Widget ccw1 = visibleFairyWidget(client, InterfaceID.Fairyrings._1_ANTICLOCKWISE, 20);
        Widget cw2 = visibleFairyWidget(client, InterfaceID.Fairyrings._2_CLOCKWISE, 21);
        Widget ccw2 = visibleFairyWidget(client, InterfaceID.Fairyrings._2_ANTICLOCKWISE, 22);
        Widget cw3 = visibleFairyWidget(client, InterfaceID.Fairyrings._3_CLOCKWISE, 23);
        Widget ccw3 = visibleFairyWidget(client, InterfaceID.Fairyrings._3_ANTICLOCKWISE, 24);
        Widget rootW = visibleWidget(client, GROUP_FAIRY_RING, 0);

        boolean open = confirmW != null || cw1 != null || ccw1 != null || rootW != null;

        Widget logRoot = visibleWidget(client, GROUP_FAIRY_RING_LOG, 0);
        Widget logContents = visibleWidget(client, InterfaceID.FairyringsLog.CONTENTS);
        if (logContents == null)
        {
            logContents = visibleWidget(client, GROUP_FAIRY_RING_LOG, 8);
        }
        Widget logFaves = visibleWidget(client, InterfaceID.FairyringsLog.FAVES);
        if (logFaves == null)
        {
            logFaves = visibleWidget(client, GROUP_FAIRY_RING_LOG, 9);
        }
        boolean logOpen = logRoot != null || logContents != null || logFaves != null;

        JsonArray logEntries = new JsonArray();
        if (logOpen)
        {
            Set<String> seenCodes = new HashSet<>();
            // 1. Favorites (FAVE_1..FAVE_10 = children 141..150, FAVE_CODE_1..10 = children 151..160)
            for (int f = 0; f < 10 && logEntries.size() < MAX_FAIRY_RING_LOG_ENTRIES; f++)
            {
                Widget faveRow = visibleWidget(client, GROUP_FAIRY_RING_LOG, 141 + f);
                Widget faveCode = visibleWidget(client, GROUP_FAIRY_RING_LOG, 151 + f);
                if (faveRow == null && faveCode == null)
                {
                    continue;
                }
                String rawCodeText = faveCode != null ? sanitizeText(faveCode.getText()) : "";
                String rawRowText = faveRow != null ? sanitizeText(faveRow.getText()) : "";
                String rawRowName = faveRow != null ? sanitizeText(faveRow.getName()) : "";
                String parsedCode = extractFairyRingCode(rawCodeText);
                if (parsedCode == null)
                {
                    parsedCode = extractFairyRingCode(rawRowName);
                }
                if (parsedCode == null)
                {
                    parsedCode = extractFairyRingCode(rawRowText);
                }
                if (parsedCode == null || !seenCodes.add(parsedCode))
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(faveRow != null ? faveRow : faveCode);
                if (box == null)
                {
                    continue;
                }
                String label = cleanFairyLogLabel(rawRowText, parsedCode);
                JsonObject row = new JsonObject();
                row.addProperty("code", parsedCode);
                row.addProperty("label", label);
                row.addProperty("favorite", true);
                row.add("box", box);
                logEntries.add(row);
            }

            // 2. Dynamic/static children inside FAVES (381:9)
            if (logFaves != null)
            {
                collectFairyLogWidgets(logFaves, null, true, seenCodes, logEntries);
            }

            // 3. Regular log entries inside CONTENTS (381:8) + static code widgets (381:12..139)
            Rectangle contentsBounds = logContents != null ? logContents.getBounds() : null;
            Rectangle clipBounds = (contentsBounds != null && !contentsBounds.isEmpty()) ? contentsBounds : null;
            if (logContents != null)
            {
                collectFairyLogWidgets(logContents, clipBounds, false, seenCodes, logEntries);
            }
            for (int childId = 12; childId <= 139 && logEntries.size() < MAX_FAIRY_RING_LOG_ENTRIES; childId += 2)
            {
                Widget entry = visibleWidget(client, GROUP_FAIRY_RING_LOG, childId);
                if (entry == null)
                {
                    continue;
                }
                addFairyLogWidget(entry, clipBounds, false, seenCodes, logEntries);
            }
        }

        JsonObject dials = new JsonObject();
        dials.add("left", buildFairyDialObj(VARBIT_FAIRY_RING_LEFT, rawLeft, leftL,
            open ? widgetBoundsArray(cw1) : null, open ? widgetBoundsArray(ccw1) : null));
        dials.add("middle", buildFairyDialObj(VARBIT_FAIRY_RING_MIDDLE, rawMid, midL,
            open ? widgetBoundsArray(cw2) : null, open ? widgetBoundsArray(ccw2) : null));
        dials.add("right", buildFairyDialObj(VARBIT_FAIRY_RING_RIGHT, rawRight, rightL,
            open ? widgetBoundsArray(cw3) : null, open ? widgetBoundsArray(ccw3) : null));

        JsonObject fr = new JsonObject();
        fr.addProperty("open", open);
        fr.addProperty("current_code", code);
        fr.add("dials", dials);
        addNullable(fr, "confirm_box", open ? widgetBoundsArray(confirmW) : null);
        fr.addProperty("travel_log_open", logOpen);
        fr.add("travel_log_entries", logEntries);
        return fr;
    }

    private static void collectFairyLogWidgets(
        Widget parent,
        Rectangle clipBounds,
        boolean favorite,
        Set<String> seenCodes,
        JsonArray dest)
    {
        for (Widget child : allWidgetChildren(parent))
        {
            if (dest.size() >= MAX_FAIRY_RING_LOG_ENTRIES)
            {
                break;
            }
            if (child == null || child.isHidden())
            {
                continue;
            }
            addFairyLogWidget(child, clipBounds, favorite, seenCodes, dest);
        }
    }

    private static void addFairyLogWidget(
        Widget w,
        Rectangle clipBounds,
        boolean favorite,
        Set<String> seenCodes,
        JsonArray dest)
    {
        String text = sanitizeText(w.getText());
        String name = sanitizeText(w.getName());
        String action = firstNonEmptyAction(w.getActions());
        String code = extractFairyRingCode(action);
        if (code == null)
        {
            code = extractFairyRingCode(name);
        }
        if (code == null)
        {
            code = extractFairyRingCode(text);
        }
        if (code == null)
        {
            for (Widget sub : allWidgetChildren(w))
            {
                if (sub != null && !sub.isHidden())
                {
                    code = extractFairyRingCode(sanitizeText(sub.getText()));
                    if (code != null)
                    {
                        break;
                    }
                }
            }
        }
        if (code == null || !seenCodes.add(code))
        {
            return;
        }
        Rectangle r = w.getBounds();
        if (r == null || r.isEmpty())
        {
            return;
        }
        if (clipBounds != null)
        {
            Rectangle clipped = clipBounds.intersection(r);
            if (clipped.isEmpty() || clipped.width < 4 || clipped.height < 4)
            {
                return;
            }
            r = clipped;
        }
        String label = cleanFairyLogLabel(!text.isEmpty() ? text : name, code);
        JsonObject row = new JsonObject();
        row.addProperty("code", code);
        row.addProperty("label", label);
        row.addProperty("favorite", favorite);
        row.add("box", rect(r));
        dest.add(row);
    }

    static String extractFairyRingCode(String raw)
    {
        if (raw == null || raw.isEmpty())
        {
            return null;
        }
        String upper = sanitizeText(raw).toUpperCase(Locale.ROOT);
        int len = upper.length();
        for (int i = 0; i < len; i++)
        {
            char c0 = upper.charAt(i);
            if (c0 < 'A' || c0 > 'D')
            {
                continue;
            }
            if (i > 0 && Character.isLetter(upper.charAt(i - 1)))
            {
                continue;
            }
            // Match contiguous "DKR" or spaced "D K R"
            int idx1 = i + 1;
            while (idx1 < len && upper.charAt(idx1) == ' ')
            {
                idx1++;
            }
            if (idx1 >= len)
            {
                continue;
            }
            char c1 = upper.charAt(idx1);
            if (c1 < 'I' || c1 > 'L')
            {
                continue;
            }
            int idx2 = idx1 + 1;
            while (idx2 < len && upper.charAt(idx2) == ' ')
            {
                idx2++;
            }
            if (idx2 >= len)
            {
                continue;
            }
            char c2 = upper.charAt(idx2);
            if (c2 < 'P' || c2 > 'S')
            {
                continue;
            }
            if (idx2 + 1 < len && Character.isLetter(upper.charAt(idx2 + 1)))
            {
                continue;
            }
            return "" + c0 + c1 + c2;
        }
        return null;
    }

    private static String cleanFairyLogLabel(String raw, String code)
    {
        if (raw == null || raw.isEmpty())
        {
            return "";
        }
        String cleaned = raw.replaceAll("(?i)\\b" + code.charAt(0) + "\\s*" + code.charAt(1) + "\\s*" + code.charAt(2) + "\\b", "");
        cleaned = cleaned.replaceAll("^[\\s:\\-–]+", "").replaceAll("[\\s:\\-–]+$", "").trim();
        return cleaned;
    }

    private static JsonObject emptySpiritTreeUi()
    {
        JsonObject st = new JsonObject();
        st.addProperty("open", false);
        st.addProperty("title", "");
        st.add("options", new JsonArray());
        return st;
    }

    private static JsonObject buildSpiritTreeUi(Client client)
    {
        Widget layer1 = visibleWidget(client, InterfaceID.Menu.LJ_LAYER1);
        if (layer1 == null)
        {
            layer1 = visibleWidget(client, GROUP_ADVENTURE_MENU, 3);
        }
        Widget layer2 = visibleWidget(client, InterfaceID.Menu.LJ_LAYER2);
        if (layer2 == null)
        {
            layer2 = visibleWidget(client, GROUP_ADVENTURE_MENU, 0);
        }
        if (layer1 == null && layer2 == null)
        {
            return buildMenuNewAsSpiritTreeUi(client);
        }

        String title = "";
        if (layer2 != null)
        {
            title = sanitizeText(layer2.getText());
            if (title.isEmpty())
            {
                for (Widget child : allWidgetChildren(layer2))
                {
                    if (child != null && !child.isHidden())
                    {
                        String t = sanitizeText(child.getText());
                        if (!t.isEmpty())
                        {
                            title = t;
                            break;
                        }
                    }
                }
            }
        }

        JsonArray options = new JsonArray();
        if (layer1 != null)
        {
            for (Widget child : allWidgetChildren(layer1))
            {
                if (child == null || child.isHidden())
                {
                    continue;
                }
                String rawText = child.getText();
                String clean = sanitizeText(rawText);
                if (clean.isEmpty())
                {
                    clean = sanitizeText(child.getName());
                }
                if (clean.isEmpty())
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(child);
                if (box == null)
                {
                    continue;
                }
                String[] parsed = splitHotkeyLabel(clean);
                String lowerRaw = rawText != null ? rawText.toLowerCase(Locale.ROOT) : "";
                boolean enabled = !lowerRaw.contains("<str>")
                    && !lowerRaw.contains("col=5f5f5f")
                    && !lowerRaw.contains("col=7f7f7f");
                JsonObject row = new JsonObject();
                row.addProperty("hotkey", parsed[0]);
                row.addProperty("label", parsed[1]);
                row.addProperty("enabled", enabled);
                row.add("box", box);
                options.add(row);
            }
        }

        JsonObject st = new JsonObject();
        st.addProperty("open", true);
        st.addProperty("title", title);
        st.add("options", options);
        return st;
    }

    /**
     * Read modern OSRS multi-column selection modal {@code InterfaceID.MENU_NEW} (group 947),
     * used by Skills necklace, Games necklace, and other 6+ option teleport/travel menus.
     */
    private static JsonObject buildMenuNewAsSpiritTreeUi(Client client)
    {
        Widget titleW = visibleWidget(client, InterfaceID.MenuNew.TITLE);
        if (titleW == null)
        {
            titleW = visibleWidget(client, GROUP_MENU_NEW, 3);
        }
        Widget textLayer = visibleWidget(client, InterfaceID.MenuNew.TEXT);
        if (textLayer == null)
        {
            textLayer = visibleWidget(client, GROUP_MENU_NEW, 9);
        }
        Widget contentScroll = visibleWidget(client, InterfaceID.MenuNew.CONTENT_SCROLL);
        if (contentScroll == null)
        {
            contentScroll = visibleWidget(client, GROUP_MENU_NEW, 7);
        }
        Widget content = visibleWidget(client, InterfaceID.MenuNew.CONTENT);
        if (content == null)
        {
            content = visibleWidget(client, GROUP_MENU_NEW, 5);
        }
        if (titleW == null && textLayer == null && contentScroll == null && content == null)
        {
            return emptySpiritTreeUi();
        }

        String title = titleW != null ? sanitizeText(titleW.getText()) : "";
        if (title.isEmpty() && titleW != null)
        {
            for (Widget child : allWidgetChildren(titleW))
            {
                if (child != null && !child.isHidden())
                {
                    String t = sanitizeText(child.getText());
                    if (!t.isEmpty())
                    {
                        title = t;
                        break;
                    }
                }
            }
        }

        JsonArray options = new JsonArray();
        Set<String> seen = new HashSet<>();
        Widget[] containers = new Widget[]{textLayer, contentScroll, content};
        for (Widget container : containers)
        {
            if (container == null)
            {
                continue;
            }
            for (Widget child : allWidgetChildren(container))
            {
                if (child == null || child.isHidden())
                {
                    continue;
                }
                String rawText = child.getText();
                String clean = sanitizeText(rawText);
                if (clean.isEmpty())
                {
                    clean = sanitizeText(child.getName());
                }
                if (clean.isEmpty() || clean.equalsIgnoreCase(title))
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(child);
                if (box == null)
                {
                    continue;
                }
                String[] parsed = splitHotkeyLabel(clean);
                String dedupeKey = parsed[0] + "|" + parsed[1].toLowerCase(Locale.ROOT);
                if (!seen.add(dedupeKey))
                {
                    continue;
                }
                String lowerRaw = rawText != null ? rawText.toLowerCase(Locale.ROOT) : "";
                boolean enabled = !lowerRaw.contains("<str>")
                    && !lowerRaw.contains("col=5f5f5f")
                    && !lowerRaw.contains("col=7f7f7f");
                JsonObject row = new JsonObject();
                row.addProperty("hotkey", parsed[0]);
                row.addProperty("label", parsed[1]);
                row.addProperty("enabled", enabled);
                row.add("box", box);
                options.add(row);
            }
            if (options.size() > 0)
            {
                break;
            }
        }

        if (title.isEmpty() && options.size() == 0)
        {
            return emptySpiritTreeUi();
        }
        JsonObject st = new JsonObject();
        st.addProperty("open", true);
        st.addProperty("title", title);
        st.add("options", options);
        return st;
    }

    private static JsonObject emptyGliderUi()
    {
        JsonObject gl = new JsonObject();
        gl.addProperty("open", false);
        gl.add("destinations", new JsonArray());
        return gl;
    }

    private static JsonObject buildGliderUi(Client client)
    {
        Widget root = visibleWidget(client, GROUP_GLIDER_MAP, 0);
        Widget gtBtn = visibleWidget(client, InterfaceID.Glidermap.GRANDTREE_BUTTON);
        if (gtBtn == null)
        {
            gtBtn = visibleWidget(client, GROUP_GLIDER_MAP, 4);
        }
        if (root == null && gtBtn == null)
        {
            return emptyGliderUi();
        }

        int[] compIds = new int[]{
            InterfaceID.Glidermap.GRANDTREE_BUTTON,
            InterfaceID.Glidermap.WHITEWOLFMOUNTAIN_BUTTON,
            InterfaceID.Glidermap.VARROCK_BUTTON,
            InterfaceID.Glidermap.ALKHARID_BUTTON,
            InterfaceID.Glidermap.KARAMJA_BUTTON,
            InterfaceID.Glidermap.OGREAREA_BUTTON,
            InterfaceID.Glidermap.APEATOLL_BUTTON
        };
        int[] childIds = new int[]{4, 7, 10, 13, 16, 21, 25};
        String[] names = new String[]{
            "Ta Quir Priw", "Sindarpos", "Lemanto Andra", "Kar-Hewo",
            "Gandius", "Lemantolly Undri", "Ookookolly Undri"
        };
        String[] locations = new String[]{
            "Grand Tree", "White Wolf Mountain", "Digsite", "Al Kharid",
            "Karamja", "Feldip Hills", "Ape Atoll"
        };
        String[] codes = new String[]{
            "Gnome", "White Wolf", "Varrock", "Al Kharid",
            "Karamja", "Feldip", "Ape Atoll"
        };

        JsonArray destinations = new JsonArray();
        for (int i = 0; i < childIds.length; i++)
        {
            Widget btn = visibleWidget(client, compIds[i]);
            if (btn == null)
            {
                btn = visibleWidget(client, GROUP_GLIDER_MAP, childIds[i]);
            }
            if (btn == null)
            {
                continue;
            }
            JsonArray box = widgetBoundsArray(btn);
            if (box == null)
            {
                continue;
            }
            JsonObject row = new JsonObject();
            row.addProperty("name", names[i]);
            row.addProperty("location", locations[i]);
            row.addProperty("code", codes[i]);
            row.add("box", box);
            destinations.add(row);
        }

        JsonObject gl = new JsonObject();
        gl.addProperty("open", true);
        gl.add("destinations", destinations);
        return gl;
    }

    private static JsonObject emptyCharterUi()
    {
        JsonObject ch = new JsonObject();
        ch.addProperty("open", false);
        ch.add("destinations", new JsonArray());
        return ch;
    }

    private static JsonObject buildCharterUi(Client client)
    {
        Widget content = visibleWidget(client, InterfaceID.SailingMenu.CONTENT);
        if (content == null)
        {
            content = visibleWidget(client, GROUP_CHARTER_SHIP, 3);
        }
        Widget root = visibleWidget(client, GROUP_CHARTER_SHIP, 0);
        if (content == null && root == null)
        {
            return emptyCharterUi();
        }

        List<Widget> candidates = new ArrayList<>();
        if (content != null)
        {
            candidates.addAll(allWidgetChildren(content));
        }
        for (int childId = 4; childId <= 35; childId++)
        {
            Widget w = visibleWidget(client, GROUP_CHARTER_SHIP, childId);
            if (w != null)
            {
                candidates.add(w);
            }
        }

        JsonArray destinations = new JsonArray();
        Set<String> seenNames = new HashSet<>();
        for (Widget w : candidates)
        {
            if (w == null || w.isHidden())
            {
                continue;
            }
            JsonArray box = widgetBoundsArray(w);
            if (box == null)
            {
                continue;
            }
            String rawText = w.getText();
            String cleanText = sanitizeText(rawText);
            String cleanName = sanitizeText(w.getName());
            String action = firstNonEmptyAction(w.getActions());
            String destName = !cleanName.isEmpty() ? cleanName : (!cleanText.isEmpty() ? cleanText : action);
            if (destName.isEmpty())
            {
                continue;
            }
            // Strip trailing fare suffix e.g. "Brimhaven (1,600 coins)" or "Brimhaven - 1,600 gp"
            int fareGp = parseCoinsInt(cleanText);
            if (fareGp == 0 && !cleanName.isEmpty())
            {
                fareGp = parseCoinsInt(cleanName);
            }
            String displayName = destName
                .replaceAll("\\s*\\([0-9,]+\\s*(?:coins?|gp)\\)", "")
                .replaceAll("\\s*[-–:]\\s*[0-9,]+\\s*(?:coins?|gp)", "")
                .trim();
            String lower = displayName.toLowerCase(Locale.ROOT);
            if (displayName.isEmpty() || lower.equals("close") || lower.equals("charter") || lower.equals("sailing"))
            {
                continue;
            }
            if (!seenNames.add(lower))
            {
                continue;
            }
            String lowerRaw = rawText != null ? rawText.toLowerCase(Locale.ROOT) : "";
            boolean enabled = !lowerRaw.contains("<str>")
                && !lowerRaw.contains("col=5f5f5f")
                && !lowerRaw.contains("col=7f7f7f")
                && !lowerRaw.contains("col=ff0000");

            JsonObject row = new JsonObject();
            row.addProperty("name", displayName);
            row.addProperty("fare_gp", fareGp);
            row.addProperty("enabled", enabled);
            row.add("box", box);
            destinations.add(row);
        }

        JsonObject ch = new JsonObject();
        ch.addProperty("open", true);
        ch.add("destinations", destinations);
        return ch;
    }

    private static JsonObject emptyMinigameTabUi()
    {
        JsonObject mg = new JsonObject();
        mg.addProperty("open", false);
        mg.addProperty("selected_activity", "");
        mg.add("dropdown_box", JsonNull.INSTANCE);
        mg.add("teleport_box", JsonNull.INSTANCE);
        mg.addProperty("cooldown_s", 0);
        mg.add("activities", new JsonArray());
        return mg;
    }

    private static JsonObject buildMinigameTabUi(Client client)
    {
        Widget root = visibleWidget(client, GROUP_GROUPING, 0);
        Widget teleportW = visibleWidget(client, InterfaceID.Grouping.TELEPORT);
        if (teleportW == null)
        {
            teleportW = visibleWidget(client, GROUP_GROUPING, 32);
        }
        Widget dropdownTop = visibleWidget(client, InterfaceID.Grouping.DROPDOWN_TOP);
        if (dropdownTop == null)
        {
            dropdownTop = visibleWidget(client, GROUP_GROUPING, 6);
        }
        Widget currentGame = visibleWidget(client, InterfaceID.Grouping.CURRENTGAME);
        if (currentGame == null)
        {
            currentGame = visibleWidget(client, GROUP_GROUPING, 11);
        }
        Widget sideChannels = visibleWidget(client, GROUP_SIDE_CHANNELS, 0);
        boolean open = root != null || teleportW != null || dropdownTop != null || currentGame != null;
        if (!open)
        {
            return emptyMinigameTabUi();
        }

        String selectedActivity = currentGame != null ? sanitizeText(currentGame.getText()) : "";
        if (selectedActivity.isEmpty() && dropdownTop != null)
        {
            selectedActivity = sanitizeText(dropdownTop.getText());
        }

        int cooldownS = 0;
        Widget teleText = visibleWidget(client, InterfaceID.Grouping.TELEPORT_TEXT1);
        if (teleText == null)
        {
            teleText = visibleWidget(client, GROUP_GROUPING, 34);
        }
        if (teleText != null)
        {
            String rawTele = sanitizeText(teleText.getText()).toLowerCase(Locale.ROOT);
            if (rawTele.contains("min") || rawTele.contains("sec") || rawTele.contains(":"))
            {
                int n = parseCoinsInt(rawTele);
                if (n > 0)
                {
                    cooldownS = rawTele.contains("min") ? n * 60 : n;
                }
            }
        }

        JsonArray activities = new JsonArray();
        Widget ddContents = visibleWidget(client, InterfaceID.Grouping.DROPDOWN_CONTENTS);
        if (ddContents == null)
        {
            ddContents = visibleWidget(client, GROUP_GROUPING, 22);
        }
        if (ddContents != null)
        {
            Set<String> seen = new HashSet<>();
            for (Widget child : allWidgetChildren(ddContents))
            {
                if (child == null || child.isHidden())
                {
                    continue;
                }
                String name = sanitizeText(child.getText());
                if (name.isEmpty())
                {
                    name = sanitizeText(child.getName());
                }
                if (name.isEmpty() || !seen.add(name.toLowerCase(Locale.ROOT)))
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(child);
                if (box == null)
                {
                    continue;
                }
                JsonObject row = new JsonObject();
                row.addProperty("name", name);
                row.add("box", box);
                activities.add(row);
            }
        }

        JsonObject mg = new JsonObject();
        mg.addProperty("open", true);
        mg.addProperty("selected_activity", selectedActivity);
        addNullable(mg, "dropdown_box", widgetBoundsArray(dropdownTop));
        addNullable(mg, "teleport_box", widgetBoundsArray(teleportW));
        mg.addProperty("cooldown_s", cooldownS);
        mg.add("activities", activities);
        if (sideChannels != null)
        {
            addNullable(mg, "side_channels_box", widgetBoundsArray(sideChannels));
        }
        return mg;
    }

    private static final String[] BIRDHOUSE_LOCATIONS = new String[]{
        "verdant_south", "verdant_north", "mushroom_meadow", "tar_swamp"
    };
    private static final String[] BIRDHOUSE_TIERS = new String[]{
        "regular", "oak", "willow", "teak", "maple", "mahogany", "yew", "magic", "redwood"
    };
    private static final String[] HERB_CROPS = new String[]{
        "guam", "marrentill", "tarromin", "harralander", "ranarr", "toadflax",
        "irit", "avantoe", "kwuarm", "snapdragon", "cadantine", "lantadyme",
        "dwarf_weed", "torstol"
    };

    public static JsonObject buildFarmingStateOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        int regionId = 0;
        if (loggedIn && client != null)
        {
            Player local = client.getLocalPlayer();
            WorldPoint wp = local != null ? local.getWorldLocation() : null;
            if (wp != null)
            {
                regionId = wp.getRegionID();
            }
        }
        out.addProperty("region_id", regionId);

        JsonArray patches = new JsonArray();
        for (int i = 0; i < 5; i++)
        {
            int varbit = VARBIT_FARMING_BASE + i;
            int raw = (loggedIn && client != null) ? readVarbitSafe(client, varbit) : 0;
            patches.add(decodeFarmingPatch(i, varbit, raw));
        }
        out.add("patches", patches);

        JsonArray birdhouses = new JsonArray();
        for (int i = 0; i < BIRDHOUSE_LOCATIONS.length; i++)
        {
            int varp = VARP_BIRDHOUSE_BASE + i;
            int raw = (loggedIn && client != null) ? readVarpSafe(client, varp) : 0;
            birdhouses.add(decodeBirdhouse(BIRDHOUSE_LOCATIONS[i], varp, raw));
        }
        out.add("birdhouses", birdhouses);
        return out;
    }

    static JsonObject decodeFarmingPatch(int slot, int varbit, int raw)
    {
        String state;
        String crop = "";
        int stage = 0;
        if (raw < 0 || raw > 255)
        {
            state = "unknown";
        }
        else if (raw == 0)
        {
            state = "empty";
        }
        else if (raw <= 3)
        {
            state = "empty";
            crop = "weeds";
            stage = raw;
        }
        else if (raw <= 101)
        {
            int idx = (raw - 4) / 7;
            int off = (raw - 4) % 7;
            crop = idx < HERB_CROPS.length ? HERB_CROPS[idx] : ("crop_" + idx);
            if (off <= 3)
            {
                state = "growing";
                stage = off;
            }
            else
            {
                state = "ready";
                stage = 4;
            }
        }
        else if (raw <= 127)
        {
            state = "growing";
            crop = "crop_" + raw;
            stage = raw - 102;
        }
        else if (raw <= 169)
        {
            state = "diseased";
            stage = raw - 128;
        }
        else if (raw <= 191)
        {
            state = "dead";
            stage = raw - 170;
        }
        else if (raw <= 203)
        {
            state = "diseased";
            stage = raw - 192;
        }
        else
        {
            state = "dead";
            stage = raw - 204;
        }

        JsonObject row = new JsonObject();
        row.addProperty("slot", slot);
        row.addProperty("varbit", varbit);
        row.addProperty("raw", raw);
        row.addProperty("state", state);
        row.addProperty("crop", crop);
        row.addProperty("stage", stage);
        return row;
    }

    static JsonObject decodeBirdhouse(String location, int varp, int raw)
    {
        String state;
        String tier;
        if (raw <= 0)
        {
            state = "empty";
            tier = "none";
        }
        else
        {
            int tierIdx = (raw - 1) / 3;
            tier = (tierIdx >= 0 && tierIdx < BIRDHOUSE_TIERS.length) ? BIRDHOUSE_TIERS[tierIdx] : "unknown";
            int rem = raw % 3;
            if (rem == 1)
            {
                state = "built";
            }
            else if (rem == 2)
            {
                state = "seeded";
            }
            else
            {
                state = "ready";
            }
        }
        JsonObject row = new JsonObject();
        row.addProperty("location", location);
        row.addProperty("varp", varp);
        row.addProperty("raw", raw);
        row.addProperty("state", state);
        row.addProperty("tier", tier);
        return row;
    }

    public static JsonObject buildShopOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("open", false);
            out.addProperty("title", "");
            out.add("items", new JsonArray());
            out.addProperty("buy_mode", "1");
            return out;
        }

        Widget itemsWidget = visibleWidget(client, InterfaceID.Shopmain.ITEMS);
        if (itemsWidget == null)
        {
            itemsWidget = visibleWidget(client, GROUP_SHOP, 16);
        }
        Widget frameWidget = visibleWidget(client, InterfaceID.Shopmain.FRAME);
        if (frameWidget == null)
        {
            frameWidget = visibleWidget(client, GROUP_SHOP, 1);
        }
        boolean open = itemsWidget != null || frameWidget != null;
        if (!open)
        {
            out.addProperty("open", false);
            out.addProperty("title", "");
            out.add("items", new JsonArray());
            out.addProperty("buy_mode", "1");
            return out;
        }

        String title = "";
        if (frameWidget != null)
        {
            title = sanitizeText(frameWidget.getText());
            if (title.isEmpty())
            {
                for (Widget child : allWidgetChildren(frameWidget))
                {
                    if (child != null && !child.isHidden())
                    {
                        String t = sanitizeText(child.getText());
                        if (!t.isEmpty())
                        {
                            title = t;
                            break;
                        }
                    }
                }
            }
        }

        JsonArray items = new JsonArray();
        if (itemsWidget != null)
        {
            Widget[] children = directSlotChildren(itemsWidget);
            if (children != null)
            {
                for (int slot = 0; slot < children.length; slot++)
                {
                    Widget child = children[slot];
                    if (child == null || child.isHidden())
                    {
                        continue;
                    }
                    int itemId = child.getItemId();
                    if (itemId <= 0)
                    {
                        continue;
                    }
                    String name = sanitizeText(child.getName());
                    if (name.isEmpty())
                    {
                        name = resolveItemName(client, itemId);
                    }
                    JsonObject row = new JsonObject();
                    row.addProperty("slot", slot);
                    row.addProperty("item_id", itemId);
                    row.addProperty("name", name);
                    row.addProperty("qty", Math.max(0, child.getItemQuantity()));
                    addNullable(row, "box", widgetBoundsArray(child));
                    items.add(row);
                }
            }
        }

        out.addProperty("open", true);
        out.addProperty("title", title);
        out.add("items", items);
        out.addProperty("buy_mode", detectShopBuyMode(client));
        return out;
    }

    private static String detectShopBuyMode(Client client)
    {
        int[] textChildren = new int[]{9, 11, 13, 15};
        String[] modes = new String[]{"1", "5", "10", "50"};
        for (int i = 0; i < textChildren.length; i++)
        {
            Widget w = visibleWidget(client, GROUP_SHOP, textChildren[i]);
            if (w != null && w.getText() != null && w.getText().toLowerCase(Locale.ROOT).contains("ffffff"))
            {
                return modes[i];
            }
        }
        return "1";
    }

    private static final int[] CLUE_MAP_GROUPS = new int[]{
        GROUP_CLUE_MAP_PRIMARY, 86, 87, 102, 267, 314, 316, 317, 318,
        337, 338, 339, 340, 341, 342, 343, 344, 346, 347, 348, 349,
        350, 351, 352, 353, 354, 355, 356, 357, 358, 359, 360, 361, 362
    };

    public static JsonObject buildClueOnly(Client client)
    {
        JsonObject out = new JsonObject();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);

        if (!loggedIn || client == null)
        {
            out.addProperty("open", false);
            out.addProperty("kind", "none");
            out.add("text_lines", new JsonArray());
            out.add("map_widget_id", JsonNull.INSTANCE);
            out.add("puzzle", emptyPuzzleObject());
            return out;
        }

        // 1. Text Clue (Group 203)
        Widget clueText = visibleWidget(client, InterfaceID.TrailCluetext.TEXT);
        if (clueText == null)
        {
            clueText = visibleWidget(client, GROUP_CLUE_TEXT, 2);
        }
        if (clueText != null)
        {
            JsonArray lines = new JsonArray();
            String raw = clueText.getText();
            if (raw != null)
            {
                for (String line : raw.replace("<br>", "\n").split("\\r?\\n"))
                {
                    String clean = sanitizeText(line);
                    if (!clean.isEmpty())
                    {
                        lines.add(clean);
                    }
                }
            }
            out.addProperty("open", true);
            out.addProperty("kind", "text");
            out.add("text_lines", lines);
            out.add("map_widget_id", JsonNull.INSTANCE);
            out.add("puzzle", emptyPuzzleObject());
            return out;
        }

        // 2. Puzzle Box (Group 306)
        Widget puzzlePieces = visibleWidget(client, InterfaceID.TrailSlidepuzzle.PIECES);
        if (puzzlePieces == null)
        {
            puzzlePieces = visibleWidget(client, GROUP_PUZZLE_BOX, 4);
        }
        if (puzzlePieces != null)
        {
            JsonArray tiles = new JsonArray();
            JsonArray tileBoxes = new JsonArray();
            int emptyIdx = -1;
            Widget[] children = directSlotChildren(puzzlePieces);
            for (int i = 0; i < 25; i++)
            {
                Widget cell = (children != null && i < children.length) ? children[i] : null;
                int tid = (cell != null && !cell.isHidden() && cell.getItemId() > 0) ? cell.getItemId() : -1;
                if (tid == -1 && emptyIdx == -1)
                {
                    emptyIdx = i;
                }
                tiles.add(tid);
                JsonArray box = (cell != null && !cell.isHidden()) ? widgetBoundsArray(cell) : null;
                tileBoxes.add(box != null ? box : rect(new Rectangle(0, 0, 0, 0)));
            }
            JsonObject puzzle = new JsonObject();
            puzzle.add("tiles", tiles);
            puzzle.addProperty("empty_index", emptyIdx);
            puzzle.add("tile_boxes", tileBoxes);

            out.addProperty("open", true);
            out.addProperty("kind", "puzzle_box");
            out.add("text_lines", new JsonArray());
            out.add("map_widget_id", JsonNull.INSTANCE);
            out.add("puzzle", puzzle);
            return out;
        }

        // 3. Clue Map (Group 205 or TRAIL_MAP groups)
        for (int mapGroup : CLUE_MAP_GROUPS)
        {
            if (visibleWidget(client, mapGroup, 0) != null || visibleWidget(client, mapGroup, 1) != null)
            {
                out.addProperty("open", true);
                out.addProperty("kind", "map");
                out.add("text_lines", new JsonArray());
                out.addProperty("map_widget_id", mapGroup);
                out.add("puzzle", emptyPuzzleObject());
                return out;
            }
        }

        out.addProperty("open", false);
        out.addProperty("kind", "none");
        out.add("text_lines", new JsonArray());
        out.add("map_widget_id", JsonNull.INSTANCE);
        out.add("puzzle", emptyPuzzleObject());
        return out;
    }

    private static JsonObject emptyPuzzleObject()
    {
        JsonObject p = new JsonObject();
        p.add("tiles", new JsonArray());
        p.addProperty("empty_index", -1);
        p.add("tile_boxes", new JsonArray());
        return p;
    }

    static JsonObject buildSlayerObject(Client client)
    {
        JsonObject sl = new JsonObject();
        if (client == null || client.getGameState() != GameState.LOGGED_IN)
        {
            sl.addProperty("task_id", 0);
            sl.addProperty("remaining", 0);
            sl.addProperty("master_id", 0);
            sl.addProperty("master_name", "");
            return sl;
        }
        int remaining = Math.max(0, readVarpSafe(client, VARP_SLAYER_COUNT));
        int taskId = Math.max(0, readVarpSafe(client, VARP_SLAYER_TARGET));
        int masterId = readVarbitSafe(client, VARBIT_SLAYER_MASTER);
        if (masterId <= 0)
        {
            masterId = readVarpSafe(client, VARBIT_SLAYER_MASTER);
        }
        masterId = Math.max(0, masterId);
        sl.addProperty("task_id", taskId);
        sl.addProperty("remaining", remaining);
        sl.addProperty("master_id", masterId);
        sl.addProperty("master_name", decodeSlayerMaster(masterId));
        return sl;
    }

    static String decodeSlayerMaster(int masterId)
    {
        switch (masterId)
        {
            case 1: return "Turael/Spria";
            case 2: return "Mazchna";
            case 3: return "Vannaka";
            case 4: return "Chaeldar";
            case 5: return "Nieve/Steve";
            case 6: return "Duradel/Kuradal";
            case 7: return "Krystilia";
            case 8: return "Konar";
            default: return "";
        }
    }

    private static int readVarpSafe(Client client, int varpId)
    {
        try
        {
            return client.getVarpValue(varpId);
        }
        catch (Exception ignored)
        {
            return 0;
        }
    }

    public static JsonObject buildProjections(Client client, List<RpcHttpServer.TileSpec> tiles)
    {
        JsonObject out = new JsonObject();
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("exact", true);

        Player local = (loggedIn && client != null) ? client.getLocalPlayer() : null;
        WorldPoint playerTile = local != null ? local.getWorldLocation() : null;
        if (playerTile != null)
        {
            out.add("player_tile", triple(playerTile.getX(), playerTile.getY(), playerTile.getPlane()));
        }
        else
        {
            out.add("player_tile", JsonNull.INSTANCE);
        }

        if (client != null)
        {
            out.add("camera_yaw_pitch", pair(client.getCameraYaw(), client.getCameraPitch()));
        }
        else
        {
            out.add("camera_yaw_pitch", pair(0, 0));
        }

        WorldView view = null;
        if (loggedIn && client != null)
        {
            view = local != null && local.getWorldView() != null
                ? local.getWorldView()
                : client.getTopLevelWorldView();
        }
        Rectangle viewport = client != null
            ? new Rectangle(
                client.getViewportXOffset(),
                client.getViewportYOffset(),
                client.getViewportWidth(),
                client.getViewportHeight())
            : new Rectangle(0, 0, 0, 0);

        int defaultPlane = playerTile != null
            ? playerTile.getPlane()
            : (view != null ? view.getPlane() : 0);

        JsonArray projections = new JsonArray();
        if (tiles != null)
        {
            for (RpcHttpServer.TileSpec spec : tiles)
            {
                if (spec == null)
                {
                    continue;
                }
                int tx = spec.getX();
                int ty = spec.getY();
                int tp = spec.getPlane() != null ? spec.getPlane() : defaultPlane;

                JsonObject row = new JsonObject();
                row.add("tile", triple(tx, ty, tp));

                int dist = playerTile != null
                    ? chebyshevDistance(playerTile, new WorldPoint(tx, ty, tp))
                    : -1;
                boolean inScene = false;
                JsonArray minimapPt = null;
                boolean onMinimap = false;
                JsonArray canvasPt = null;
                boolean inViewport = false;

                if (loggedIn && client != null && view != null && tp == view.getPlane())
                {
                    LocalPoint lp = LocalPoint.fromWorld(view, tx, ty);
                    if (lp != null && lp.isInScene())
                    {
                        inScene = true;
                        try
                        {
                            Point mm = Perspective.localToMinimap(client, lp);
                            if (mm != null)
                            {
                                minimapPt = pair(mm.getX(), mm.getY());
                                onMinimap = true;
                            }
                        }
                        catch (Exception ignored)
                        {
                            // Defensive guard for headless/partial client mocks.
                        }
                        try
                        {
                            Point cv = Perspective.localToCanvas(client, lp, tp);
                            if (cv != null)
                            {
                                canvasPt = pair(cv.getX(), cv.getY());
                                inViewport = isInViewport(viewport, canvasPt, null);
                            }
                        }
                        catch (Exception ignored)
                        {
                            // Defensive guard for headless/partial client mocks.
                        }
                    }
                }

                row.addProperty("in_scene", inScene);
                row.addProperty("distance", dist);
                addNullable(row, "minimap_point", minimapPt);
                row.addProperty("on_minimap", onMinimap);
                addNullable(row, "canvas_point", canvasPt);
                row.addProperty("in_viewport", inViewport);
                projections.add(row);
            }
        }
        out.add("projections", projections);
        return out;
    }

    public static JsonObject buildSnapshot(Client client, BankCache bankCache)
    {
        return buildSnapshot(
            client,
            new RuntimeState(bankCache, null, Collections.emptyList(), Collections.emptyList(), Collections.emptyList())
        );
    }

    public static JsonObject buildSnapshot(Client client, RuntimeState state)
    {
        RuntimeState effective = state != null ? state : RuntimeState.EMPTY;
        JsonObject out = new JsonObject();
        long now = System.currentTimeMillis();
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        int tick = client != null ? client.getTickCount() : 0;
        int world = client != null ? client.getWorld() : 0;

        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", now);
        out.addProperty("tick", tick);
        out.addProperty("logged_in", loggedIn);
        out.addProperty("world", world);
        addNullable(out, "client_pointer", buildClientPointer(client));

        if (!loggedIn || client == null)
        {
            out.add("player", emptyPlayerObject());
            out.add("skills", new JsonObject());
            JsonArray emptyInv = new JsonArray();
            out.add("inventory", emptyInv);
            out.add("inventory_meta", buildInventoryMeta(emptyInv));
            out.add("active_tab", JsonNull.INSTANCE);
            out.add("tabs", new JsonObject());
            out.addProperty("shift_drop_enabled", false);
            out.add("selected_widget", emptySelectedWidgetObject());
            out.add("equipment", new JsonArray());
            out.add("bank", buildBankObject(false, effective.getBankCache()));
            out.add("ge_offers", new JsonArray());
            out.add("menu", emptyMenuObject());
            out.add("last_selection", effective.getLastSelection() != null
                ? effective.getLastSelection().deepCopy() : JsonNull.INSTANCE);
            out.add("recent_selections", copyJsonList(effective.getRecentSelections()));
            out.add("dialogue", emptyDialogueObject());
            out.add("makex", emptyMakexObject());
            out.add("input_prompt", emptyInputPromptObject());
            out.add("ui_modals", buildCompactUiModals(client));
            out.add("recent_chat", copyJsonList(effective.getRecentChat()));
            out.add("recent_xp_drops", copyJsonList(effective.getRecentXpDrops()));
            out.add("recent_varbit_diffs", copyJsonList(effective.getRecentVarbitDiffs()));
            out.add("dismissible_npcs", new JsonArray());
            out.add("combat", buildCombatObject(false, Collections.emptyList(), effective.getRecentHitsplats()));
            out.addProperty("safe_poh", false);
            {
                JsonObject prayerBlock = buildPrayerOnly(client);
                prayerBlock.remove("schema"); prayerBlock.remove("ts_ms"); prayerBlock.remove("tick"); prayerBlock.remove("logged_in");
                out.add("prayer", prayerBlock);
            }
            out.add("window", client != null ? buildWindow(client) : emptyWindowObject());
            return out;
        }

        out.add("player", buildPlayer(client, effective.getIdleTicks()));
        out.add("skills", buildSkills(client));
        JsonArray inv = buildInventory(client);
        out.add("inventory", inv);
        out.add("inventory_meta", buildInventoryMeta(inv));
        out.addProperty("active_tab", readActiveTab(client));
        out.add("tabs", buildTabs(client));
        out.addProperty("shift_drop_enabled", isShiftDropEnabled(client));
        out.add("selected_widget", buildSelectedWidget(client));
        out.add("equipment", buildEquipment(client));

        boolean bankOpen = isBankOpen(client);
        BankCache effectiveBank = effective.getBankCache();
        if (bankOpen)
        {
            ItemContainer bankContainer = client.getItemContainer(InventoryID.BANK);
            if (bankContainer != null)
            {
                effectiveBank = captureBankCache(bankContainer, tick);
            }
        }
        out.add("bank", buildBankObject(bankOpen, effectiveBank));

        out.add("ge_offers", buildGeOffers(client));
        out.add("menu", buildMenu(client));
        out.add("last_selection", effective.getLastSelection() != null
            ? effective.getLastSelection().deepCopy() : JsonNull.INSTANCE);
        out.add("recent_selections", copyJsonList(effective.getRecentSelections()));
        out.add("dialogue", buildDialogue(client));
        out.add("makex", buildMakexObject(client));
        out.add("input_prompt", buildInputPrompt(client));
        out.add("ui_modals", buildCompactUiModals(client));
        out.add("recent_chat", copyJsonList(effective.getRecentChat()));
        out.add("recent_xp_drops", copyJsonList(effective.getRecentXpDrops()));
        out.add("recent_varbit_diffs", copyJsonList(effective.getRecentVarbitDiffs()));
        out.add("dismissible_npcs", buildDismissibleNpcs(client));
        JsonObject combat = buildCombat(client, effective.getRecentHitsplats());
        out.add("combat", combat);
        boolean inCombat = combat.has("in_combat") && combat.get("in_combat").getAsBoolean();
        boolean hasAttackers = combat.has("attackers") && combat.getAsJsonArray("attackers").size() > 0;
        out.addProperty("safe_poh", computeSafePoh(client, inCombat, hasAttackers));
        {
            JsonObject prayerBlock = buildPrayerOnly(client);
            prayerBlock.remove("schema"); prayerBlock.remove("ts_ms"); prayerBlock.remove("tick"); prayerBlock.remove("logged_in");
            out.add("prayer", prayerBlock);
        }
        out.add("window", buildWindow(client));
        return out;
    }

    static boolean isCanonicalPohTemplateRegion(int region)
    {
        return region == 7513 || region == 7514 || region == 7769 || region == 7770;
    }

    static boolean isSafePohRoomChunk(int templatePlane, int templateX, int templateY)
    {
        if (templatePlane != 0)
        {
            return false;
        }
        return (templateX == 1856 && templateY == 5704) // Garden
            || (templateX == 1872 && templateY == 5704) // Formal Garden
            || (templateX == 1872 && templateY == 5712) // Superior Garden
            || (templateX == 1864 && templateY == 5728) // Achievement Gallery
            || (templateX == 1880 && templateY == 5720) // Portal Nexus
            || (templateX == 1864 && templateY == 5736); // Portal Chamber
    }

    static boolean isPohSanctuaryFixtureId(int objectId)
    {
        return (objectId >= 29237 && objectId <= 29241) // Pools (Restoration..Ornate)
            || objectId == 49993 // Pool variant
            || (objectId >= 29154 && objectId <= 29156) // Jewellery Boxes
            || objectId == 31924 // Jewellery Box variant
            || objectId == 4525 // Exit Portal
            || (objectId >= 33354 && objectId <= 33410) // Portal Nexus
            || (objectId >= 13615 && objectId <= 13635); // Portal Chamber portals
    }

    static boolean isPohHazardId(int objectId)
    {
        // Boxing Ring 13126..13132, Fencing Ring 13133..13136, Combat Ring 13137
        return objectId >= 13126 && objectId <= 13137;
    }

    static boolean computeSafePohChunkGeometry(int[][][] chunks, int plane, int cx, int cy)
    {
        if (chunks == null || plane < 0 || plane >= 4 || plane >= chunks.length)
        {
            return false;
        }
        int[][] planeChunks = chunks[plane];
        if (planeChunks == null || cx < 0 || cx >= 13 || cy < 0 || cy >= 13)
        {
            return false;
        }
        if (cx >= planeChunks.length || planeChunks[cx] == null || cy >= planeChunks[cx].length)
        {
            return false;
        }
        int myChunk = planeChunks[cx][cy];
        if (myChunk == -1)
        {
            return false;
        }
        for (int x = 0; x < planeChunks.length; x++)
        {
            int[] col = planeChunks[x];
            if (col == null)
            {
                continue;
            }
            for (int y = 0; y < col.length; y++)
            {
                int c = col[y];
                if (c == -1)
                {
                    continue;
                }
                int tx = ((c >> 14) & 0x3FF) * 8;
                int ty = ((c >> 3) & 0x7FF) * 8;
                int region = ((tx >> 6) << 8) | (ty >> 6);
                if (!isCanonicalPohTemplateRegion(region))
                {
                    return false;
                }
            }
        }
        int myTx = ((myChunk >> 14) & 0x3FF) * 8;
        int myTy = ((myChunk >> 3) & 0x7FF) * 8;
        int myTp = (myChunk >> 24) & 3;
        return isSafePohRoomChunk(myTp, myTx, myTy);
    }

    private static int checkTileForPohObjects(Tile tile, boolean inCurrentChunk, boolean withinHazardRange)
    {
        // Returns -1 on hazard found, 1 on sanctuary fixture found (in current chunk), 0 otherwise
        if (tile == null)
        {
            return 0;
        }
        boolean foundFixture = false;
        TileObject[] singles = new TileObject[]{
            tile.getWallObject(),
            tile.getGroundObject(),
            tile.getDecorativeObject()
        };
        for (TileObject obj : singles)
        {
            if (obj == null)
            {
                continue;
            }
            int id = obj.getId();
            if (withinHazardRange && isPohHazardId(id))
            {
                return -1;
            }
            if (inCurrentChunk && isPohSanctuaryFixtureId(id))
            {
                foundFixture = true;
            }
        }
        TileObject[] gameObjects = tile.getGameObjects();
        if (gameObjects != null)
        {
            for (TileObject go : gameObjects)
            {
                if (go == null)
                {
                    continue;
                }
                int id = go.getId();
                if (withinHazardRange && isPohHazardId(id))
                {
                    return -1;
                }
                if (inCurrentChunk && isPohSanctuaryFixtureId(id))
                {
                    foundFixture = true;
                }
            }
        }
        return foundFixture ? 1 : 0;
    }

    static boolean computeSafePoh(Client client, boolean inCombat, boolean hasAttackers)
    {
        try
        {
            if (client == null || client.getGameState() != GameState.LOGGED_IN || inCombat || hasAttackers)
            {
                return false;
            }
            if (!client.isInInstancedRegion())
            {
                return false;
            }
            int[][][] chunks = client.getInstanceTemplateChunks();
            if (chunks == null)
            {
                return false;
            }
            Player local = client.getLocalPlayer();
            if (local == null)
            {
                return false;
            }
            WorldView view = local.getWorldView() != null
                ? local.getWorldView()
                : client.getTopLevelWorldView();
            if (view == null)
            {
                return false;
            }

            WorldPoint wp = local.getWorldLocation();
            LocalPoint lp = local.getLocalLocation();
            int plane = wp != null ? wp.getPlane() : view.getPlane();
            int sceneX;
            int sceneY;
            if (lp != null)
            {
                sceneX = lp.getSceneX();
                sceneY = lp.getSceneY();
            }
            else if (wp != null)
            {
                sceneX = wp.getX() - view.getBaseX();
                sceneY = wp.getY() - view.getBaseY();
            }
            else
            {
                return false;
            }
            if (sceneX < 0 || sceneX >= 104 || sceneY < 0 || sceneY >= 104)
            {
                return false;
            }
            int cx = sceneX / 8;
            int cy = sceneY / 8;

            if (!computeSafePohChunkGeometry(chunks, plane, cx, cy))
            {
                return false;
            }

            // Fail-closed PvP area check (VarbitID.PVP_AREA_CLIENT == 8121)
            if (client.getVarbitValue(VarbitID.PVP_AREA_CLIENT) != 0)
            {
                return false;
            }

            // Fail-closed: 0 visible NPCs with combatLevel > 0 in loaded scene
            Iterable<? extends NPC> npcs = view.npcs();
            if (npcs != null)
            {
                for (NPC npc : npcs)
                {
                    if (npc == null)
                    {
                        continue;
                    }
                    if (npc.getCombatLevel() > 0)
                    {
                        return false;
                    }
                    NPCComposition comp = npc.getTransformedComposition();
                    if (comp == null)
                    {
                        comp = npc.getComposition();
                    }
                    if (comp != null && comp.getCombatLevel() > 0)
                    {
                        return false;
                    }
                }
            }

            // Scene scan: >= 1 sanctuary fixture in current 8x8 chunk, 0 hazards in current chunk or within 8 tiles
            Scene scene = view.getScene();
            if (scene == null)
            {
                return false;
            }
            Tile[][][] allTiles = scene.getTiles();
            if (allTiles == null || plane < 0 || plane >= allTiles.length || allTiles[plane] == null)
            {
                return false;
            }
            Tile[][] planeTiles = allTiles[plane];
            int chunkMinX = cx * 8;
            int chunkMaxX = chunkMinX + 7;
            int chunkMinY = cy * 8;
            int chunkMaxY = chunkMinY + 7;
            int scanMinX = Math.max(0, Math.min(chunkMinX, sceneX - 8));
            int scanMaxX = Math.min(planeTiles.length - 1, Math.max(chunkMaxX, sceneX + 8));
            boolean foundFixture = false;

            for (int x = scanMinX; x <= scanMaxX; x++)
            {
                Tile[] col = planeTiles[x];
                if (col == null)
                {
                    continue;
                }
                int scanMinY = Math.max(0, Math.min(chunkMinY, sceneY - 8));
                int scanMaxY = Math.min(col.length - 1, Math.max(chunkMaxY, sceneY + 8));
                for (int y = scanMinY; y <= scanMaxY; y++)
                {
                    boolean inCurrentChunk = (x >= chunkMinX && x <= chunkMaxX && y >= chunkMinY && y <= chunkMaxY);
                    boolean withinHazardRange = inCurrentChunk
                        || Math.max(Math.abs(x - sceneX), Math.abs(y - sceneY)) <= 8;
                    int status = checkTileForPohObjects(col[y], inCurrentChunk, withinHazardRange);
                    if (status < 0)
                    {
                        return false;
                    }
                    if (status > 0)
                    {
                        foundFixture = true;
                    }
                }
            }
            return foundFixture;
        }
        catch (Exception ignored)
        {
            return false;
        }
    }

    public static JsonObject buildEntities(Client client, int radius)
    {
        return buildEntities(
            client,
            new RpcHttpServer.EntityQuery(radius, true, null, null, RpcHttpServer.DEFAULT_ENTITY_LIMIT),
            Collections.emptyMap(),
            null
        );
    }

    public static JsonObject buildEntities(Client client, RpcHttpServer.EntityQuery query)
    {
        return buildEntities(client, query, Collections.emptyMap(), null);
    }

    public static JsonObject buildEntities(
        Client client,
        RpcHttpServer.EntityQuery query,
        Map<Integer, WorldPoint> previousNpcTiles)
    {
        return buildEntities(client, query, previousNpcTiles, null);
    }

    public static JsonObject buildEntities(
        Client client,
        RpcHttpServer.EntityQuery query,
        Map<Integer, WorldPoint> previousNpcTiles,
        SceneDeltaCache cache)
    {
        long startNs = System.nanoTime();
        RpcHttpServer.EntityQuery q = query != null
            ? query
            : new RpcHttpServer.EntityQuery(20, true, null, null, RpcHttpServer.DEFAULT_ENTITY_LIMIT);
        Map<Integer, WorldPoint> prevTiles = previousNpcTiles != null ? previousNpcTiles : Collections.emptyMap();
        int radius = q.getRadius();
        boolean actionableOnly = q.isActionable();
        String nameNeedle = q.getNameFilter() != null ? q.getNameFilter().toLowerCase(Locale.ROOT) : null;
        int[] tileFilter = q.getTileFilter();
        int limit = q.getLimit();

        JsonObject out = new JsonObject();
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("ts_ms", System.currentTimeMillis());
        boolean loggedIn = client != null && client.getGameState() == GameState.LOGGED_IN;
        out.addProperty("tick", client != null ? client.getTickCount() : 0);
        out.addProperty("logged_in", loggedIn);
        out.addProperty("radius", radius);
        out.addProperty("actionable", actionableOnly);
        out.addProperty("limit", limit);
        if (q.getNameFilter() != null)
        {
            out.addProperty("name", q.getNameFilter());
        }
        if (tileFilter != null)
        {
            out.add("tile", triple(tileFilter[0], tileFilter[1], tileFilter[2]));
        }

        JsonArray npcs = new JsonArray();
        JsonArray objects = new JsonArray();
        JsonArray groundItems = new JsonArray();
        out.add("npcs", npcs);
        out.add("objects", objects);
        out.add("ground_items", groundItems);

        if (!loggedIn || client == null)
        {
            out.addProperty("cache_hit", false);
            out.addProperty("build_us", Math.max(0L, (System.nanoTime() - startNs) / 1000L));
            return out;
        }

        Player local = client.getLocalPlayer();
        if (local == null)
        {
            out.addProperty("cache_hit", false);
            out.addProperty("build_us", Math.max(0L, (System.nanoTime() - startNs) / 1000L));
            return out;
        }
        WorldPoint playerTile = local.getWorldLocation();
        if (playerTile == null)
        {
            out.addProperty("cache_hit", false);
            out.addProperty("build_us", Math.max(0L, (System.nanoTime() - startNs) / 1000L));
            return out;
        }

        WorldView view = local.getWorldView() != null ? local.getWorldView() : client.getTopLevelWorldView();
        if (view == null)
        {
            out.addProperty("cache_hit", false);
            out.addProperty("build_us", Math.max(0L, (System.nanoTime() - startNs) / 1000L));
            return out;
        }

        Rectangle viewport = new Rectangle(
            client.getViewportXOffset(),
            client.getViewportYOffset(),
            client.getViewportWidth(),
            client.getViewportHeight()
        );
        Point pointer = client.getMouseCanvasPosition();

        boolean useObjectCache = cache != null && cache.getObjectCount() > 0;

        // Always read live view.npcs() when available (O(active NPCs), never touches 104x104 Scene tiles).
        // Relying on SceneDeltaCache for NPCs drops pre-existing NPCs across GameState.LOADING chunk shifts
        // because RuneLite does not re-fire NpcSpawned for already-loaded NPCs after scene shifts.
        List<JsonObject> npcCandidates = new ArrayList<>();
        Iterable<? extends NPC> liveNpcs = view.npcs();
        Iterable<? extends NPC> npcSource = liveNpcs != null
            ? liveNpcs
            : (cache != null ? cache.getNpcs() : null);
        if (npcSource != null)
        {
            for (NPC npc : npcSource)
            {
                if (npc == null)
                {
                    continue;
                }
                WorldPoint npcTile = npc.getWorldLocation();
                if (npcTile == null || npcTile.getPlane() != playerTile.getPlane())
                {
                    continue;
                }
                int dist = chebyshevDistance(playerTile, npcTile);
                if (dist > radius)
                {
                    continue;
                }
                if (!matchesTile(npcTile, tileFilter))
                {
                    continue;
                }
                String npcName = resolveNpcName(npc);
                if (!matchesName(npcName, nameNeedle))
                {
                    continue;
                }
                WorldPoint prevTile = prevTiles.get(npc.getIndex());
                npcCandidates.add(serializeNpc(client, npc, npcName, npcTile, dist, prevTile, viewport, pointer));
            }
        }
        sortByDistanceAndAdd(npcCandidates, limit, npcs);

        // Collect all matching scene objects & ground items, sort by ascending distance, then apply limit.
        List<JsonObject> objectCandidates = new ArrayList<>();
        List<JsonObject> groundItemCandidates = new ArrayList<>();
        Set<String> seenObjects = new HashSet<>();
        int plane = view.getPlane();

        if (useObjectCache)
        {
            for (TileObject cachedObj : cache.getObjects())
            {
                if (cachedObj == null)
                {
                    continue;
                }
                WorldPoint wp = cachedObj.getWorldLocation();
                if (wp == null || wp.getPlane() != playerTile.getPlane())
                {
                    continue;
                }
                if (chebyshevDistance(playerTile, wp) > radius)
                {
                    continue;
                }
                addTileObject(client, cachedObj, playerTile, plane, viewport, pointer,
                    actionableOnly, nameNeedle, tileFilter, seenObjects, objectCandidates);
            }

            for (Map.Entry<WorldPoint, List<SceneDeltaCache.GroundItemEntry>> entry : cache.getGroundItems().entrySet())
            {
                WorldPoint tileWp = entry.getKey();
                if (tileWp == null || tileWp.getPlane() != playerTile.getPlane())
                {
                    continue;
                }
                int tileDist = chebyshevDistance(playerTile, tileWp);
                if (tileDist > radius || !matchesTile(tileWp, tileFilter))
                {
                    continue;
                }
                for (SceneDeltaCache.GroundItemEntry giEntry : entry.getValue())
                {
                    if (giEntry == null || giEntry.getItem() == null || giEntry.getItem().getId() < 0
                        || giEntry.getQuantity() <= 0)
                    {
                        continue;
                    }
                    String itemName = resolveItemName(client, giEntry.getItem().getId());
                    if (!matchesName(itemName, nameNeedle))
                    {
                        continue;
                    }
                    JsonArray canvasPt = giEntry.getTile() != null
                        ? localToCanvasArray(client, giEntry.getTile().getLocalLocation(), plane)
                        : null;
                    JsonObject gi = new JsonObject();
                    gi.addProperty("id", giEntry.getItem().getId());
                    gi.addProperty("name", itemName);
                    gi.addProperty("qty", giEntry.getQuantity());
                    gi.addProperty("ha_price", resolveItemHaPrice(client, giEntry.getItem().getId()));
                    gi.add("tile", triple(tileWp.getX(), tileWp.getY(), tileWp.getPlane()));
                    gi.addProperty("distance", tileDist);
                    addNullable(gi, "canvas_point", canvasPt);
                    gi.addProperty("in_viewport", isInViewport(viewport, canvasPt, null));
                    groundItemCandidates.add(gi);
                }
            }
        }
        else
        {
            Scene scene = view.getScene();
            if (scene != null)
            {
                Tile[][][] allTiles = scene.getTiles();
                if (allTiles != null && plane >= 0 && plane < allTiles.length && allTiles[plane] != null)
                {
                    Tile[][] planeTiles = allTiles[plane];
                    int baseX = view.getBaseX();
                    int baseY = view.getBaseY();
                    int minSceneX = Math.max(0, (playerTile.getX() - radius) - baseX);
                    int maxSceneX = Math.min(planeTiles.length - 1, (playerTile.getX() + radius) - baseX);

                    for (int sx = minSceneX; sx <= maxSceneX; sx++)
                    {
                        Tile[] col = planeTiles[sx];
                        if (col == null)
                        {
                            continue;
                        }
                        int minSceneY = Math.max(0, (playerTile.getY() - radius) - baseY);
                        int maxSceneY = Math.min(col.length - 1, (playerTile.getY() + radius) - baseY);
                        for (int sy = minSceneY; sy <= maxSceneY; sy++)
                        {
                            Tile tile = col[sy];
                            if (tile == null)
                            {
                                continue;
                            }
                            WorldPoint tileWp = tile.getWorldLocation();
                            if (tileFilter != null && tileWp != null && !matchesTile(tileWp, tileFilter))
                            {
                                continue;
                            }

                            // Ground items
                            List<TileItem> tileItems = tile.getGroundItems();
                            if (tileItems != null && !tileItems.isEmpty() && tileWp != null)
                            {
                                int tileDist = chebyshevDistance(playerTile, tileWp);
                                JsonArray canvasPt = localToCanvasArray(client, tile.getLocalLocation(), plane);
                                for (TileItem item : tileItems)
                                {
                                    if (item == null || item.getId() < 0)
                                    {
                                        continue;
                                    }
                                    String itemName = resolveItemName(client, item.getId());
                                    if (!matchesName(itemName, nameNeedle))
                                    {
                                        continue;
                                    }
                                    JsonObject gi = new JsonObject();
                                    gi.addProperty("id", item.getId());
                                    gi.addProperty("name", itemName);
                                    gi.addProperty("qty", item.getQuantity());
                                    gi.addProperty("ha_price", resolveItemHaPrice(client, item.getId()));
                                    gi.add("tile", triple(tileWp.getX(), tileWp.getY(), tileWp.getPlane()));
                                    gi.addProperty("distance", tileDist);
                                    addNullable(gi, "canvas_point", canvasPt);
                                    gi.addProperty("in_viewport", isInViewport(viewport, canvasPt, null));
                                    groundItemCandidates.add(gi);
                                }
                            }

                            // Tile objects
                            addTileObject(client, tile.getWallObject(), playerTile, plane, viewport, pointer,
                                actionableOnly, nameNeedle, tileFilter, seenObjects, objectCandidates);
                            addTileObject(client, tile.getGroundObject(), playerTile, plane, viewport, pointer,
                                actionableOnly, nameNeedle, tileFilter, seenObjects, objectCandidates);
                            addTileObject(client, tile.getDecorativeObject(), playerTile, plane, viewport, pointer,
                                actionableOnly, nameNeedle, tileFilter, seenObjects, objectCandidates);
                            TileObject[] gameObjects = tile.getGameObjects();
                            if (gameObjects != null)
                            {
                                for (TileObject go : gameObjects)
                                {
                                    addTileObject(client, go, playerTile, plane, viewport, pointer,
                                        actionableOnly, nameNeedle, tileFilter, seenObjects, objectCandidates);
                                }
                            }
                        }
                    }
                }
            }
        }
        sortByDistanceAndAdd(objectCandidates, limit, objects);
        sortByDistanceAndAdd(groundItemCandidates, limit, groundItems);

        out.addProperty("cache_hit", useObjectCache);
        out.addProperty("build_us", Math.max(0L, (System.nanoTime() - startNs) / 1000L));
        return out;
    }

    private static String resolveNpcName(NPC npc)
    {
        if (npc == null)
        {
            return "";
        }
        String name = sanitizeText(npc.getName());
        if (!name.isEmpty())
        {
            return name;
        }
        NPCComposition comp = npc.getTransformedComposition();
        if (comp == null)
        {
            comp = npc.getComposition();
        }
        return comp != null ? sanitizeText(comp.getName()) : "";
    }

    public static JsonObject buildCollision(Client client, int radius)
    {
        int tick = client != null ? client.getTickCount() : 0;
        if (client == null || client.getGameState() != GameState.LOGGED_IN)
        {
            return buildCollisionPayload(tick, 0, 0, 0, 0, 0, new int[0][0]);
        }

        WorldView top = client.getTopLevelWorldView();
        Player local = client.getLocalPlayer();
        if (top == null || local == null)
        {
            return buildCollisionPayload(tick, 0, 0, 0, 0, 0, new int[0][0]);
        }

        WorldPoint wp = local.getWorldLocation();
        CollisionData[] maps = top.getCollisionMaps();
        int plane = top.getPlane();
        if (wp == null || maps == null || plane < 0 || plane >= maps.length || maps[plane] == null)
        {
            return buildCollisionPayload(tick, 0, 0, Math.max(0, plane), 0, 0, new int[0][0]);
        }

        int[][] raw = maps[plane].getFlags();
        if (raw == null || raw.length == 0)
        {
            return buildCollisionPayload(tick, 0, 0, plane, 0, 0, new int[0][0]);
        }

        int baseX = top.getBaseX();
        int baseY = top.getBaseY();
        int sizeX = Math.min(top.getSizeX(), raw.length);
        int sizeY = Math.min(top.getSizeY(), raw[0].length);

        return sliceCollisionGrid(tick, raw, baseX, baseY, sizeX, sizeY, wp.getX(), wp.getY(), plane, radius);
    }

    /**
     * Slices a RuneLite {@code flags[sceneX][sceneY]} array around {@code (centerX, centerY)}
     * into row-major {@code flags[dy][dx]} order corresponding to world tile {@code (originX + dx, originY + dy)}.
     */
    static JsonObject sliceCollisionGrid(
        int tick,
        int[][] sceneFlags,
        int baseX,
        int baseY,
        int sizeX,
        int sizeY,
        int centerX,
        int centerY,
        int plane,
        int radius)
    {
        if (sceneFlags == null || sizeX <= 0 || sizeY <= 0)
        {
            return buildCollisionPayload(tick, 0, 0, plane, 0, 0, new int[0][0]);
        }

        int minX = Math.max(baseX, centerX - radius);
        int maxX = Math.min(baseX + sizeX - 1, centerX + radius);
        int minY = Math.max(baseY, centerY - radius);
        int maxY = Math.min(baseY + sizeY - 1, centerY + radius);

        if (minX > maxX || minY > maxY)
        {
            return buildCollisionPayload(tick, centerX, centerY, plane, 0, 0, new int[0][0]);
        }

        int width = maxX - minX + 1;
        int height = maxY - minY + 1;
        int[][] rows = new int[height][width];

        for (int dy = 0; dy < height; dy++)
        {
            int sy = (minY - baseY) + dy;
            for (int dx = 0; dx < width; dx++)
            {
                int sx = (minX - baseX) + dx;
                rows[dy][dx] = sceneFlags[sx][sy];
            }
        }

        return buildCollisionPayload(tick, minX, minY, plane, width, height, rows);
    }

    static JsonObject buildCollisionPayload(
        int tick,
        int originX,
        int originY,
        int plane,
        int width,
        int height,
        int[][] rows)
    {
        JsonObject out = new JsonObject();
        out.addProperty("schema", RpcHttpServer.SCHEMA_VERSION);
        out.addProperty("tick", tick);
        out.add("origin", pair(originX, originY));
        out.addProperty("plane", plane);
        out.addProperty("width", width);
        out.addProperty("height", height);
        JsonArray flagsArray = new JsonArray();
        if (rows != null)
        {
            for (int[] row : rows)
            {
                JsonArray rowArr = new JsonArray();
                if (row != null)
                {
                    for (int f : row)
                    {
                        rowArr.add(f);
                    }
                }
                flagsArray.add(rowArr);
            }
        }
        out.add("flags", flagsArray);
        return out;
    }

    public static BankCache captureBankCache(ItemContainer container, int tick)
    {
        if (container == null)
        {
            return BankCache.EMPTY;
        }
        Item[] items = container.getItems();
        if (items == null)
        {
            return new BankCache(Collections.emptyList(), tick);
        }
        List<BankItem> out = new ArrayList<>();
        for (Item item : items)
        {
            if (item == null || item.getId() < 0 || item.getQuantity() <= 0)
            {
                continue;
            }
            out.add(new BankItem(item.getId(), item.getQuantity()));
        }
        return new BankCache(out, tick);
    }

    static JsonObject buildBankObject(boolean open, BankCache cache)
    {
        JsonObject bank = new JsonObject();
        bank.addProperty("open", open);
        JsonArray items = new JsonArray();
        if (cache != null)
        {
            for (BankItem bi : cache.getItems())
            {
                JsonObject row = new JsonObject();
                row.addProperty("id", bi.getId());
                row.addProperty("qty", bi.getQty());
                items.add(row);
            }
            if (cache.getLastSeenTick() != null)
            {
                bank.addProperty("last_seen_tick", cache.getLastSeenTick());
            }
            else
            {
                bank.add("last_seen_tick", JsonNull.INSTANCE);
            }
        }
        else
        {
            bank.add("last_seen_tick", JsonNull.INSTANCE);
        }
        bank.add("items", items);
        return bank;
    }

    private static JsonArray buildClientPointer(Client client)
    {
        if (client == null)
        {
            return null;
        }
        Point mouse = client.getMouseCanvasPosition();
        if (mouse == null)
        {
            return null;
        }
        return pair(mouse.getX(), mouse.getY());
    }

    private static JsonObject buildPlayer(Client client, int idleTicks)
    {
        JsonObject p = new JsonObject();
        Player local = client.getLocalPlayer();
        WorldPoint playerWp = local != null ? local.getWorldLocation() : null;
        if (playerWp != null)
        {
            p.add("tile", triple(playerWp.getX(), playerWp.getY(), playerWp.getPlane()));
        }
        else
        {
            p.add("tile", JsonNull.INSTANCE);
        }

        int animation = local != null ? local.getAnimation() : -1;
        int safeIdleTicks = Math.max(0, idleTicks);
        p.addProperty("hp", client.getBoostedSkillLevel(Skill.HITPOINTS));
        p.addProperty("max_hp", client.getRealSkillLevel(Skill.HITPOINTS));
        p.addProperty("prayer", client.getBoostedSkillLevel(Skill.PRAYER));
        p.addProperty("max_prayer", client.getRealSkillLevel(Skill.PRAYER));
        p.addProperty("run_energy", roundOneDecimal(client.getEnergy() / 100.0));
        p.addProperty("is_running", client.getVarpValue(VARP_RUN_ENABLED) == 1);
        p.addProperty("animation", animation);
        p.addProperty("is_idle", safeIdleTicks >= 1 && animation == -1);
        p.addProperty("idle_ticks", safeIdleTicks);

        Actor interacting = local != null ? local.getInteracting() : null;
        if (interacting instanceof NPC)
        {
            NPC target = (NPC) interacting;
            JsonObject inter = new JsonObject();
            inter.addProperty("kind", "npc");
            inter.addProperty("id", target.getId());
            inter.addProperty("index", target.getIndex());
            inter.addProperty("name", sanitizeText(target.getName()));
            p.add("interacting", inter);
        }
        else if (interacting instanceof Player)
        {
            // Never emit another player's plaintext display name.
            JsonObject inter = new JsonObject();
            inter.addProperty("kind", "player");
            p.add("interacting", inter);
        }
        else
        {
            p.add("interacting", JsonNull.INSTANCE);
        }

        WorldPoint destWp = null;
        LocalPoint dest = client.getLocalDestinationLocation();
        if (dest != null)
        {
            try
            {
                destWp = WorldPoint.fromLocal(client, dest);
            }
            catch (Exception ignored)
            {
                destWp = null;
            }
        }
        if (destWp != null)
        {
            p.add("destination", triple(destWp.getX(), destWp.getY(), destWp.getPlane()));
            if (playerWp != null)
            {
                p.addProperty("dest_remaining", chebyshevDistance(playerWp, destWp));
            }
            else
            {
                p.add("dest_remaining", JsonNull.INSTANCE);
            }
        }
        else
        {
            p.add("destination", JsonNull.INSTANCE);
            p.add("dest_remaining", JsonNull.INSTANCE);
        }

        p.add("slayer", buildSlayerObject(client));
        return p;
    }

    private static JsonObject buildSkills(Client client)
    {
        JsonObject skills = new JsonObject();
        for (Skill skill : Skill.values())
        {
            if (skill == Skill.OVERALL)
            {
                continue;
            }
            JsonObject entry = new JsonObject();
            entry.addProperty("level", client.getRealSkillLevel(skill));
            entry.addProperty("boosted", client.getBoostedSkillLevel(skill));
            entry.addProperty("xp", client.getSkillExperience(skill));
            skills.add(skill.getName(), entry);
        }
        return skills;
    }

    static JsonArray buildInventory(Client client)
    {
        JsonArray arr = new JsonArray();
        if (client == null)
        {
            return arr;
        }
        ItemContainer container = client.getItemContainer(InventoryID.INVENTORY);
        if (container == null)
        {
            return arr;
        }
        Item[] items = container.getItems();
        if (items == null)
        {
            return arr;
        }

        Widget invWidget = visibleWidget(client, ComponentID.INVENTORY_CONTAINER);
        Widget[] slotWidgets = null;
        if (invWidget != null)
        {
            slotWidgets = invWidget.getDynamicChildren();
            if (slotWidgets == null || slotWidgets.length == 0)
            {
                slotWidgets = invWidget.getChildren();
            }
        }

        int maxSlot = Math.min(items.length, INVENTORY_CAPACITY);
        for (int slot = 0; slot < maxSlot; slot++)
        {
            Item item = items[slot];
            if (item == null || item.getId() < 0 || item.getQuantity() <= 0)
            {
                continue;
            }
            JsonObject row = new JsonObject();
            row.addProperty("slot", slot);
            row.addProperty("id", item.getId());

            ItemComposition comp = null;
            try
            {
                comp = client.getItemDefinition(item.getId());
            }
            catch (Exception ignored)
            {
                comp = null;
            }

            row.addProperty("name", comp != null ? sanitizeText(comp.getName()) : "");
            row.addProperty("qty", item.getQuantity());
            row.addProperty("stackable", comp != null && comp.isStackable());
            row.addProperty("noted", comp != null && comp.getNote() != -1);
            row.add("actions", stringArrayNonNull(comp != null ? comp.getInventoryActions() : null));

            JsonArray slotBox = null;
            if (slotWidgets != null && slot < slotWidgets.length)
            {
                Widget sw = slotWidgets[slot];
                if (sw != null && !sw.isHidden())
                {
                    slotBox = widgetBoundsArray(sw);
                }
            }
            addNullable(row, "slot_box", slotBox);
            arr.add(row);
        }
        return arr;
    }

    static JsonObject buildInventoryMeta(JsonArray inventory)
    {
        int used = inventory != null ? Math.min(INVENTORY_CAPACITY, inventory.size()) : 0;
        int free = Math.max(0, INVENTORY_CAPACITY - used);
        JsonObject meta = new JsonObject();
        meta.addProperty("used_slots", used);
        meta.addProperty("free_slots", free);
        meta.addProperty("is_full", free == 0);
        meta.addProperty("is_empty", used == 0);
        return meta;
    }

    private static int readActiveTab(Client client)
    {
        try
        {
            return client.getVarcIntValue(VarClientInt.INVENTORY_TAB);
        }
        catch (Exception ignored)
        {
            return -1;
        }
    }

    static JsonObject buildTabs(Client client)
    {
        JsonObject tabs = new JsonObject();
        if (client == null)
        {
            return tabs;
        }
        putTabBounds(tabs, "combat", client,
            InterfaceID.Toplevel.STONE0, InterfaceID.ToplevelOsrsStretch.STONE0, InterfaceID.ToplevelPreEoc.STONE0);
        putTabBounds(tabs, "skills", client,
            InterfaceID.Toplevel.STONE1, InterfaceID.ToplevelOsrsStretch.STONE1, InterfaceID.ToplevelPreEoc.STONE1);
        putTabBounds(tabs, "quests", client,
            InterfaceID.Toplevel.STONE2, InterfaceID.ToplevelOsrsStretch.STONE2, InterfaceID.ToplevelPreEoc.STONE2);
        putTabBounds(tabs, "inventory", client,
            InterfaceID.Toplevel.STONE3, InterfaceID.ToplevelOsrsStretch.STONE3, InterfaceID.ToplevelPreEoc.STONE3,
            ComponentID.FIXED_VIEWPORT_INVENTORY_TAB, ComponentID.RESIZABLE_VIEWPORT_INVENTORY_TAB,
            ComponentID.RESIZABLE_VIEWPORT_BOTTOM_LINE_INVENTORY_TAB);
        putTabBounds(tabs, "equipment", client,
            InterfaceID.Toplevel.STONE4, InterfaceID.ToplevelOsrsStretch.STONE4, InterfaceID.ToplevelPreEoc.STONE4,
            ComponentID.FIXED_VIEWPORT_EQUIPMENT_TAB, ComponentID.RESIZABLE_VIEWPORT_EQUIPMENT_TAB);
        putTabBounds(tabs, "prayer", client,
            InterfaceID.Toplevel.STONE5, InterfaceID.ToplevelOsrsStretch.STONE5, InterfaceID.ToplevelPreEoc.STONE5,
            ComponentID.FIXED_VIEWPORT_PRAYER_TAB, ComponentID.RESIZABLE_VIEWPORT_PRAYER_TAB,
            ComponentID.RESIZABLE_VIEWPORT_BOTTOM_LINE_PRAYER_TAB);
        putTabBounds(tabs, "magic", client,
            InterfaceID.Toplevel.STONE6, InterfaceID.ToplevelOsrsStretch.STONE6, InterfaceID.ToplevelPreEoc.STONE6);
        return tabs;
    }

    private static void putTabBounds(JsonObject tabs, String name, Client client, int... componentIds)
    {
        for (int cid : componentIds)
        {
            Widget w = visibleWidget(client, cid);
            JsonArray box = widgetBoundsArray(w);
            if (box != null)
            {
                tabs.add(name, box);
                return;
            }
        }
    }

    static JsonArray buildItemList(ItemContainer container)
    {
        JsonArray arr = new JsonArray();
        if (container == null)
        {
            return arr;
        }
        Item[] items = container.getItems();
        if (items == null)
        {
            return arr;
        }
        for (int slot = 0; slot < items.length; slot++)
        {
            Item item = items[slot];
            if (item == null || item.getId() < 0 || item.getQuantity() <= 0)
            {
                continue;
            }
            JsonObject row = new JsonObject();
            row.addProperty("slot", slot);
            row.addProperty("id", item.getId());
            row.addProperty("qty", item.getQuantity());
            arr.add(row);
        }
        return arr;
    }

    private static JsonArray buildGeOffers(Client client)
    {
        JsonArray arr = new JsonArray();
        GrandExchangeOffer[] offers = client.getGrandExchangeOffers();
        if (offers == null)
        {
            return arr;
        }
        for (int slot = 0; slot < offers.length; slot++)
        {
            GrandExchangeOffer offer = offers[slot];
            if (offer == null)
            {
                continue;
            }
            GrandExchangeOfferState state = offer.getState();
            if (state == null || (state == GrandExchangeOfferState.EMPTY && offer.getItemId() <= 0))
            {
                continue;
            }
            arr.add(serializeGeOffer(slot, offer));
        }
        return arr;
    }

    static JsonObject serializeGeOffer(int slot, GrandExchangeOffer offer)
    {
        JsonObject row = new JsonObject();
        row.addProperty("slot", slot);
        row.addProperty("state", offer.getState() != null ? offer.getState().name() : "UNKNOWN");
        row.addProperty("item_id", offer.getItemId());
        row.addProperty("total_qty", offer.getTotalQuantity());
        row.addProperty("qty_sold", offer.getQuantitySold());
        row.addProperty("price", offer.getPrice());
        row.addProperty("spent", offer.getSpent());
        return row;
    }

    static JsonObject buildMenu(Client client)
    {
        Menu menu = client.getMenu();
        MenuEntry[] entries = menu != null ? menu.getMenuEntries() : client.getMenuEntries();
        boolean open = client.isMenuOpen();
        Rectangle box = open
            ? new Rectangle(client.getMenuX(), client.getMenuY(), client.getMenuWidth(), client.getMenuHeight())
            : null;
        return buildMenuObject(open, box, entries);
    }

    static JsonObject buildMenuObject(boolean open, Rectangle box, MenuEntry[] entries)
    {
        JsonObject menuObj = new JsonObject();
        menuObj.addProperty("open", open);
        if (open && box != null)
        {
            menuObj.add("box", rect(box));
        }
        else
        {
            menuObj.add("box", JsonNull.INSTANCE);
        }

        JsonArray arr = new JsonArray();
        MenuEntry firstEntry = null;
        if (entries != null && entries.length > 0)
        {
            int count = entries.length;
            for (int i = 0; i < count; i++)
            {
                MenuEntry entry = entries[i];
                if (entry == null)
                {
                    continue;
                }
                firstEntry = entry; // RuneLite stores top/default entry at the last array index.
                JsonObject serialized = serializeMenuEntry(entry);
                if (open && box != null)
                {
                    int visualRow = (count - 1) - i;
                    int rowY = box.y + MENU_HEADER_HEIGHT + visualRow * MENU_ROW_HEIGHT;
                    serialized.add("row_box", rect(new Rectangle(box.x, rowY, box.width, MENU_ROW_HEIGHT)));
                }
                else
                {
                    serialized.add("row_box", JsonNull.INSTANCE);
                }
                arr.add(serialized);
            }
        }
        menuObj.add("entries", arr);
        if (firstEntry != null)
        {
            menuObj.add("first_entry", serializeFirstMenuEntry(firstEntry));
        }
        else
        {
            menuObj.add("first_entry", JsonNull.INSTANCE);
        }
        return menuObj;
    }

    static JsonObject serializeMenuEntry(MenuEntry entry)
    {
        JsonObject row = new JsonObject();
        row.addProperty("option", sanitizeText(entry.getOption()));
        row.addProperty("target", sanitizeText(entry.getTarget()));
        row.addProperty("type", entry.getType() != null ? entry.getType().name() : "UNKNOWN");
        row.addProperty("id", entry.getIdentifier());
        row.addProperty("param0", entry.getParam0());
        row.addProperty("param1", entry.getParam1());
        return row;
    }

    static JsonObject serializeFirstMenuEntry(MenuEntry entry)
    {
        JsonObject row = serializeMenuEntry(entry);
        MenuAction action = entry.getType();
        row.addProperty("is_walk_only", isWalkAction(action));
        row.addProperty("kind", classifyMenuKind(action));
        return row;
    }

    static JsonObject serializeSelectionReceipt(MenuEntry entry, int tick, long tsMs)
    {
        JsonObject row = new JsonObject();
        row.addProperty("ts_ms", tsMs);
        row.addProperty("tick", tick);
        row.addProperty("option", sanitizeText(entry.getOption()));
        row.addProperty("target", sanitizeText(entry.getTarget()));
        MenuAction action = entry.getType();
        row.addProperty("type", action != null ? action.name() : "UNKNOWN");
        row.addProperty("id", entry.getIdentifier());
        row.addProperty("param0", entry.getParam0());
        row.addProperty("param1", entry.getParam1());
        row.addProperty("is_walk_only", isWalkAction(action));
        return row;
    }

    static boolean isWalkAction(MenuAction action)
    {
        return action == MenuAction.WALK;
    }

    static String classifyMenuKind(MenuAction action)
    {
        if (action == null)
        {
            return "other";
        }
        if (action == MenuAction.WALK)
        {
            return "walk";
        }
        String name = action.name();
        if (name.contains("NPC"))
        {
            return "npc";
        }
        if (name.contains("GAME_OBJECT") || "EXAMINE_OBJECT".equals(name))
        {
            return "object";
        }
        if (name.contains("GROUND_ITEM") || "EXAMINE_ITEM_GROUND".equals(name) || name.contains("ITEM"))
        {
            return "item";
        }
        if (name.contains("WIDGET") || name.startsWith("CC_OP"))
        {
            return "widget";
        }
        return "other";
    }

    static JsonObject buildDialogue(Client client)
    {
        if (client == null)
        {
            return emptyDialogueObject();
        }

        // 1. DIALOG_OPTION (219): selectable option list with keyboard keys "1".."N" and widget bounds
        Widget optionBox = visibleWidget(client, ComponentID.DIALOG_OPTION_OPTIONS);
        if (optionBox != null)
        {
            Widget[] children = optionBox.getChildren();
            if (children != null && children.length > 0)
            {
                String prompt = sanitizeText(children[0] != null ? children[0].getText() : null);
                List<String> options = new ArrayList<>();
                JsonArray optionItems = new JsonArray();
                int keyNum = 1;
                for (int i = 1; i < children.length; i++)
                {
                    Widget child = children[i];
                    if (child == null || child.isHidden())
                    {
                        continue;
                    }
                    String opt = sanitizeText(child.getText());
                    if (!opt.isEmpty())
                    {
                        options.add(opt);
                        JsonObject item = new JsonObject();
                        item.addProperty("key", String.valueOf(keyNum));
                        item.addProperty("index", keyNum);
                        item.addProperty("text", opt);
                        addNullable(item, "box", widgetBoundsArray(child));
                        optionItems.add(item);
                        keyNum++;
                    }
                }
                if (!options.isEmpty())
                {
                    return buildDialogueObject(
                        true,
                        "options",
                        GROUP_DIALOG_OPTION,
                        false,
                        null,
                        (prompt.isEmpty() ? null : prompt),
                        options,
                        optionItems,
                        null
                    );
                }
            }
        }

        // 2. DIALOG_NPC (231)
        Widget npcText = visibleWidget(client, ComponentID.DIALOG_NPC_TEXT);
        Widget npcContinue = visibleWidget(client, GROUP_DIALOG_NPC, 5);
        if (npcText != null || npcContinue != null)
        {
            Widget npcName = visibleWidget(client, ComponentID.DIALOG_NPC_NAME);
            String speaker = npcName != null ? sanitizeText(npcName.getText()) : null;
            String text = npcText != null ? sanitizeText(npcText.getText()) : null;
            if (text == null || text.isEmpty()) { List<String> r = collectWidgetTexts(client, GROUP_DIALOG_NPC); if (!r.isEmpty()) text = joinLines(r); }
            return buildContinueDialogue(GROUP_DIALOG_NPC, speaker, text, npcContinue);
        }

        // 3. DIALOG_PLAYER (217) — generic "Player" label to avoid exposing plaintext display name
        Widget playerText = visibleWidget(client, ComponentID.DIALOG_PLAYER_TEXT);
        Widget playerContinue = visibleWidget(client, GROUP_DIALOG_PLAYER, 5);
        if (playerText != null || playerContinue != null)
        {
            String text = playerText != null ? sanitizeText(playerText.getText()) : null;
            if (text == null || text.isEmpty()) { List<String> r = collectWidgetTexts(client, GROUP_DIALOG_PLAYER); if (!r.isEmpty()) text = joinLines(r); }
            return buildContinueDialogue(GROUP_DIALOG_PLAYER, "Player", text, playerContinue);
        }

        // 4. DIALOG_SPRITE (193)
        Widget spriteText = visibleWidget(client, ComponentID.DIALOG_SPRITE_TEXT);
        Widget spriteText2 = visibleWidget(client, GROUP_DIALOG_SPRITE, 2);
        List<Widget> group193Nodes = collectGroup193VisibleNodes(client, spriteText);
        if (!group193Nodes.isEmpty())
        {
            Widget promptWidget = spriteText != null ? spriteText : spriteText2;
            String text = promptWidget != null ? sanitizeText(promptWidget.getText()) : null;
            if (text != null && text.isEmpty())
            {
                text = null;
            }

            // 4a. Explicit clickable button descendants (excluding DIALOG_SPRITE_TEXT & continue/please-wait controls)
            List<String> buttonLabels = new ArrayList<>();
            JsonArray buttonItems = new JsonArray();
            Set<String> seenButtons = new HashSet<>();
            int btnIdx = 1;
            for (Widget w : group193Nodes)
            {
                if (w == null || w.isHidden()
                    || w == spriteText || w == spriteText2
                    || w.getId() == ComponentID.DIALOG_SPRITE_TEXT)
                {
                    continue;
                }
                JsonArray box = widgetBoundsArray(w);
                if (box == null)
                {
                    continue;
                }
                String wText = sanitizeText(w.getText());
                String wName = sanitizeText(w.getName());
                String wAction = firstNonEmptyAction(w.getActions());
                String lowerText = wText.toLowerCase(Locale.ROOT);
                String lowerName = wName.toLowerCase(Locale.ROOT);
                String lowerAction = wAction.toLowerCase(Locale.ROOT);
                if (lowerText.contains("click here to continue")
                    || lowerName.contains("click here to continue")
                    || lowerAction.contains("click here to continue")
                    || lowerText.contains("please wait")
                    || lowerName.contains("please wait")
                    || lowerAction.contains("please wait"))
                {
                    continue;
                }
                String label = !wText.isEmpty() ? wText : (!wName.isEmpty() ? wName : wAction);
                if (label.isEmpty())
                {
                    continue;
                }
                boolean hasAction = !wAction.isEmpty()
                    && !(wText.isEmpty() && wName.isEmpty() && "continue".equals(lowerAction));
                boolean hasInteractiveText = !wText.isEmpty()
                    && (w.hasListener() || isGroup193InteractiveButtonText(lowerText));
                if (!hasAction && !hasInteractiveText)
                {
                    continue;
                }
                String dedupeKey = label.toLowerCase(Locale.ROOT) + "|" + box.toString();
                if (!seenButtons.add(dedupeKey))
                {
                    continue;
                }
                buttonLabels.add(label);
                JsonObject item = new JsonObject();
                item.add("key", JsonNull.INSTANCE);
                item.addProperty("index", btnIdx++);
                item.addProperty("text", label);
                item.add("box", box);
                buttonItems.add(item);
            }
            if (!buttonLabels.isEmpty())
            {
                return buildDialogueObject(
                    true,
                    "options",
                    GROUP_DIALOG_SPRITE,
                    false,
                    null,
                    text,
                    buttonLabels,
                    buttonItems,
                    null,
                    Boolean.FALSE
                );
            }

            // 4b. Visible non-prompt child containing "please wait"
            for (Widget w : group193Nodes)
            {
                if (w == null || w.isHidden()
                    || w == spriteText || w == spriteText2
                    || w.getId() == ComponentID.DIALOG_SPRITE_TEXT)
                {
                    continue;
                }
                String wt = sanitizeText(w.getText()).toLowerCase(Locale.ROOT);
                String wn = sanitizeText(w.getName()).toLowerCase(Locale.ROOT);
                if (wt.contains("please wait") || wn.contains("please wait"))
                {
                    return buildDialogueObject(
                        true,
                        "please_wait",
                        GROUP_DIALOG_SPRITE,
                        true,
                        null,
                        text,
                        Collections.emptyList(),
                        new JsonArray(),
                        null,
                        null
                    );
                }
            }

            // 4c. Visible continuation control widget (NOT DIALOG_SPRITE_TEXT) matching "click here to continue" with valid bounds
            for (Widget w : group193Nodes)
            {
                if (w == null || w.isHidden()
                    || w == spriteText || w == spriteText2
                    || w.getId() == ComponentID.DIALOG_SPRITE_TEXT)
                {
                    continue;
                }
                String wt = sanitizeText(w.getText()).toLowerCase(Locale.ROOT);
                String wn = sanitizeText(w.getName()).toLowerCase(Locale.ROOT);
                if ((wt.contains("click here to continue") || wn.contains("click here to continue"))
                    && widgetBoundsArray(w) != null)
                {
                    return buildContinueDialogue(GROUP_DIALOG_SPRITE, null, text, w);
                }
            }

            // 4d. Fail-closed fallback: never emit continue/Space for unknown or unpopulated Group 193 modals
            return buildDialogueObject(
                true,
                "options",
                GROUP_DIALOG_SPRITE,
                false,
                null,
                text,
                Collections.emptyList(),
                new JsonArray(),
                null,
                Boolean.FALSE
            );
        }

        // 5. DIALOG_DOUBLE_SPRITE (11)
        Widget doubleSpriteText = visibleWidget(client, ComponentID.DIALOG_DOUBLE_SPRITE_TEXT);
        Widget doubleSpriteContinue = visibleWidget(client, GROUP_DIALOG_DOUBLE_SPRITE, 4);
        if (doubleSpriteText != null || doubleSpriteContinue != null)
        {
            String text = doubleSpriteText != null ? sanitizeText(doubleSpriteText.getText()) : null;
            return buildContinueDialogue(GROUP_DIALOG_DOUBLE_SPRITE, null, text, doubleSpriteContinue);
        }

        // 6. MESSAGEBOX (229)
        Widget msgText = visibleWidget(client, GROUP_MESSAGEBOX, 1);
        Widget msgContinue = visibleWidget(client, GROUP_MESSAGEBOX, 2);
        if (msgText != null || msgContinue != null)
        {
            String text = msgText != null ? sanitizeText(msgText.getText()) : null;
            if (text == null || text.isEmpty()) { List<String> r = collectWidgetTexts(client, GROUP_MESSAGEBOX); if (!r.isEmpty()) text = joinLines(r); }
            return buildContinueDialogue(GROUP_MESSAGEBOX, null, text, msgContinue);
        }

        // 6b. Opaque messagebox/dialogue groups: recursive text (229/217/219/231)
        for (int opaqueGroup : new int[]{GROUP_MESSAGEBOX, GROUP_DIALOG_PLAYER, GROUP_DIALOG_OPTION, GROUP_DIALOG_NPC})
        {
            List<String> opaque = collectWidgetTexts(client, opaqueGroup);
            if (!opaque.isEmpty())
            {
                JsonObject modal = buildConfirmationModal(client);
                String modalText = modal.get("modal_text").getAsString();
                JsonObject dlg = buildContinueDialogue(opaqueGroup, null, joinLines(opaque), null);
                if (!modalText.isEmpty()) { dlg.addProperty("modal_text", modalText); dlg.add("modal_lines", modal.getAsJsonArray("modal_lines")); }
                return dlg;
            }
        }

        // 7. LEVEL_UP (233)
        Widget lvlTitle = visibleWidget(client, GROUP_LEVEL_UP, 1);
        Widget lvlText = visibleWidget(client, GROUP_LEVEL_UP, 2);
        Widget lvlContinue = visibleWidget(client, GROUP_LEVEL_UP, 3);
        if (lvlTitle != null || lvlText != null || lvlContinue != null)
        {
            String speaker = lvlTitle != null ? sanitizeText(lvlTitle.getText()) : null;
            String text = lvlText != null ? sanitizeText(lvlText.getText()) : null;
            return buildContinueDialogue(GROUP_LEVEL_UP, speaker, text, lvlContinue);
        }

        // 8. MENU_NEW (947): Skills necklace / jewellery multi-column teleport option modal
        JsonObject menuNew = buildMenuNewAsSpiritTreeUi(client);
        if (menuNew.get("open").getAsBoolean())
        {
            JsonArray rawOpts = menuNew.getAsJsonArray("options");
            if (rawOpts != null && rawOpts.size() > 0)
            {
                String prompt = menuNew.get("title").getAsString();
                List<String> options = new ArrayList<>();
                JsonArray optionItems = new JsonArray();
                int idx = 1;
                for (int i = 0; i < rawOpts.size(); i++)
                {
                    JsonObject r = rawOpts.get(i).getAsJsonObject();
                    String lbl = r.has("label") ? r.get("label").getAsString() : "";
                    if (lbl.isEmpty())
                    {
                        continue;
                    }
                    String hk = r.has("hotkey") ? r.get("hotkey").getAsString() : "";
                    options.add(lbl);
                    JsonObject item = new JsonObject();
                    item.addProperty("key", hk.isEmpty() ? String.valueOf(idx) : hk);
                    item.addProperty("index", idx);
                    item.addProperty("text", lbl);
                    if (r.has("box") && !r.get("box").isJsonNull())
                    {
                        item.add("box", r.get("box"));
                    }
                    else
                    {
                        item.add("box", JsonNull.INSTANCE);
                    }
                    optionItems.add(item);
                    idx++;
                }
                if (!options.isEmpty())
                {
                    return buildDialogueObject(
                        true,
                        "options",
                        GROUP_MENU_NEW,
                        false,
                        null,
                        prompt.isEmpty() ? null : prompt,
                        options,
                        optionItems,
                        null
                    );
                }
            }
        }

        return emptyDialogueObject();
    }

    private static JsonObject buildContinueDialogue(
        int widgetGroup,
        String speaker,
        String text,
        Widget continueWidget)
    {
        String continueText = continueWidget != null ? sanitizeText(continueWidget.getText()) : "";
        boolean isPleaseWait = continueText.toLowerCase(Locale.ROOT).contains("please wait");
        String kind = isPleaseWait ? "please_wait" : "continue";
        JsonArray continueBox = widgetBoundsArray(continueWidget);
        return buildDialogueObject(
            true,
            kind,
            widgetGroup,
            isPleaseWait,
            speaker,
            text,
            Collections.emptyList(),
            new JsonArray(),
            continueBox
        );
    }

    static JsonObject buildDialogueObject(boolean open, String speaker, String text, List<String> options)
    {
        List<String> safeOpts = options != null ? options : Collections.emptyList();
        JsonArray optionItems = new JsonArray();
        int keyNum = 1;
        for (String o : safeOpts)
        {
            if (o != null && !o.isEmpty())
            {
                JsonObject item = new JsonObject();
                item.addProperty("key", String.valueOf(keyNum));
                item.addProperty("index", keyNum);
                item.addProperty("text", o);
                item.add("box", JsonNull.INSTANCE);
                optionItems.add(item);
                keyNum++;
            }
        }
        String kind = !open ? "closed" : (optionItems.size() > 0 ? "options" : "continue");
        return buildDialogueObject(open, kind, null, false, speaker, text, safeOpts, optionItems, null);
    }

    private static List<Widget> collectGroup193VisibleNodes(Client client, Widget spriteText)
    {
        List<Widget> out = new ArrayList<>();
        Set<Widget> seen = Collections.newSetFromMap(new IdentityHashMap<>());
        Queue<Widget> queue = new ArrayDeque<>();
        for (int childId = 0; childId <= 20; childId++)
        {
            Widget w = visibleWidget(client, GROUP_DIALOG_SPRITE, childId);
            if (w != null && seen.add(w))
            {
                queue.add(w);
            }
        }
        if (spriteText != null && !spriteText.isHidden() && seen.add(spriteText))
        {
            queue.add(spriteText);
        }
        while (!queue.isEmpty())
        {
            Widget cur = queue.poll();
            out.add(cur);
            for (Widget child : allWidgetChildren(cur))
            {
                if (child != null && !child.isHidden() && seen.add(child))
                {
                    queue.add(child);
                }
            }
        }
        return out;
    }

    private static boolean isGroup193InteractiveButtonText(String lowerText)
    {
        if (lowerText == null || lowerText.isEmpty())
        {
            return false;
        }
        return "switch world".equals(lowerText)
            || "cancel".equals(lowerText)
            || "yes".equals(lowerText)
            || "no".equals(lowerText)
            || "confirm".equals(lowerText)
            || "ok".equals(lowerText)
            || "okay".equals(lowerText)
            || "accept".equals(lowerText)
            || "decline".equals(lowerText)
            || "close".equals(lowerText)
            || "proceed".equals(lowerText)
            || "back".equals(lowerText)
            || "leave".equals(lowerText)
            || "stay".equals(lowerText)
            || "switch".equals(lowerText)
            || "don't switch".equals(lowerText)
            || "do not switch".equals(lowerText)
            || lowerText.startsWith("switch to world ")
            || lowerText.startsWith("yes,")
            || lowerText.startsWith("no,");
    }

    static JsonObject buildDialogueObject(
        boolean open,
        String kind,
        Integer widgetGroup,
        boolean isPleaseWait,
        String speaker,
        String text,
        List<String> options,
        JsonArray optionItems,
        JsonArray continueBox)
    {
        String resolvedKind = open ? (kind != null ? kind : "continue") : "closed";
        Boolean defaultHasHotkeys = "options".equals(resolvedKind) ? Boolean.TRUE : null;
        return buildDialogueObject(
            open,
            kind,
            widgetGroup,
            isPleaseWait,
            speaker,
            text,
            options,
            optionItems,
            continueBox,
            defaultHasHotkeys
        );
    }

    static JsonObject buildDialogueObject(
        boolean open,
        String kind,
        Integer widgetGroup,
        boolean isPleaseWait,
        String speaker,
        String text,
        List<String> options,
        JsonArray optionItems,
        JsonArray continueBox,
        Boolean hasHotkeys)
    {
        JsonObject dlg = new JsonObject();
        String resolvedKind = open ? (kind != null ? kind : "continue") : "closed";
        dlg.addProperty("open", open);
        dlg.addProperty("kind", resolvedKind);
        if (widgetGroup != null)
        {
            dlg.addProperty("widget_group", widgetGroup);
        }
        else
        {
            dlg.add("widget_group", JsonNull.INSTANCE);
        }
        dlg.addProperty("is_please_wait", open && isPleaseWait);
        if (open && hasHotkeys != null)
        {
            dlg.addProperty("has_hotkeys", hasHotkeys.booleanValue());
        }

        String normSpeaker = (speaker != null && !speaker.isEmpty()) ? speaker : null;
        if (normSpeaker != null)
        {
            dlg.addProperty("speaker", normSpeaker);
        }
        else
        {
            dlg.add("speaker", JsonNull.INSTANCE);
        }

        String normText = (text != null && !text.isEmpty()) ? text : null;
        if (normText != null)
        {
            dlg.addProperty("text", normText);
        }
        else
        {
            dlg.add("text", JsonNull.INSTANCE);
        }

        JsonArray opts = new JsonArray();
        List<String> optList = new ArrayList<>();
        if (options != null)
        {
            for (String o : options)
            {
                if (o != null && !o.isEmpty())
                {
                    opts.add(o);
                    optList.add(o);
                }
            }
        }
        dlg.add("options", opts);
        addNullable(dlg, "continue_box", open ? continueBox : null);
        dlg.add("option_items", (open && optionItems != null) ? optionItems : new JsonArray());

        if (open)
        {
            dlg.addProperty("dialogue_hash", computeDialogueHash(resolvedKind, widgetGroup, normSpeaker, normText, optList));
        }
        else
        {
            dlg.add("dialogue_hash", JsonNull.INSTANCE);
        }
        return dlg;
    }

    static String computeDialogueHash(
        String kind,
        Integer widgetGroup,
        String speaker,
        String text,
        List<String> options)
    {
        StringBuilder sb = new StringBuilder();
        sb.append(kind != null ? kind : "")
            .append('|')
            .append(widgetGroup != null ? widgetGroup.toString() : "")
            .append('|')
            .append(speaker != null ? speaker : "")
            .append('|')
            .append(text != null ? text : "")
            .append('|');
        if (options != null)
        {
            for (int i = 0; i < options.size(); i++)
            {
                if (i > 0)
                {
                    sb.append('\u001f');
                }
                sb.append(options.get(i));
            }
        }
        try
        {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(sb.toString().getBytes(StandardCharsets.UTF_8));
            char[] hex = "0123456789abcdef".toCharArray();
            char[] out = new char[12];
            for (int i = 0; i < 6; i++)
            {
                int v = digest[i] & 0xFF;
                out[i * 2] = hex[v >>> 4];
                out[i * 2 + 1] = hex[v & 0x0F];
            }
            return new String(out);
        }
        catch (NoSuchAlgorithmException ex)
        {
            throw new IllegalStateException("SHA-256 unavailable", ex);
        }
    }

    private static JsonArray widgetBoundsArray(Widget widget)
    {
        if (widget == null)
        {
            return null;
        }
        Rectangle bounds = widget.getBounds();
        if (bounds == null || bounds.isEmpty())
        {
            return null;
        }
        return rect(bounds);
    }

    static JsonObject buildInputPrompt(Client client)
    {
        int inputType = 0;
        String value = "";
        String title = "";
        try
        {
            inputType = client.getVarcIntValue(VarClientInt.INPUT_TYPE);
            String rawVal = client.getVarcStrValue(VarClientStr.INPUT_TEXT);
            value = sanitizeText(rawVal);
        }
        catch (Exception ignored)
        {
            // Leave defaults if varc unavailable.
        }

        Widget titleWidget = visibleWidget(client, ComponentID.CHATBOX_TITLE);
        if (titleWidget != null)
        {
            title = sanitizeText(titleWidget.getText());
        }
        Widget fullInput = visibleWidget(client, ComponentID.CHATBOX_FULL_INPUT);
        if (value.isEmpty() && fullInput != null && inputType > 0)
        {
            value = sanitizeText(fullInput.getText());
        }

        boolean open = inputType > 0 || (titleWidget != null && !title.isEmpty());
        return buildInputPromptObject(open, inputType, title, value);
    }

    static JsonObject buildInputPromptObject(boolean open, int inputType, String title, String value)
    {
        JsonObject prompt = new JsonObject();
        prompt.addProperty("open", open);
        prompt.addProperty("input_type", inputType);
        prompt.addProperty("title", title != null ? title : "");
        prompt.addProperty("value", value != null ? value : "");
        return prompt;
    }

    private static JsonArray buildDismissibleNpcs(Client client)
    {
        JsonArray out = new JsonArray();
        Player local = client.getLocalPlayer();
        WorldView view = local != null && local.getWorldView() != null
            ? local.getWorldView()
            : client.getTopLevelWorldView();
        if (view == null)
        {
            return out;
        }

        Rectangle viewport = new Rectangle(
            client.getViewportXOffset(),
            client.getViewportYOffset(),
            client.getViewportWidth(),
            client.getViewportHeight()
        );

        for (NPC npc : view.npcs())
        {
            if (npc == null)
            {
                continue;
            }
            NPCComposition comp = npc.getTransformedComposition();
            if (comp == null)
            {
                comp = npc.getComposition();
            }
            if (!hasActionIgnoreCase(comp != null ? comp.getActions() : null, "Dismiss"))
            {
                continue;
            }
            Actor interacting = npc.getInteracting();
            if (interacting != null && local != null && interacting != local)
            {
                continue;
            }
            WorldPoint tile = npc.getWorldLocation();
            JsonObject row = new JsonObject();
            row.addProperty("id", npc.getId());
            row.addProperty("index", npc.getIndex());
            row.addProperty("name", sanitizeText(npc.getName()));
            if (tile != null)
            {
                row.add("tile", triple(tile.getX(), tile.getY(), tile.getPlane()));
            }
            else
            {
                row.add("tile", JsonNull.INSTANCE);
            }
            Shape hull = npc.getConvexHull();
            JsonArray canvasPt = hull != null ? interiorPoint(hull, viewport) : null;
            if (canvasPt == null && tile != null)
            {
                canvasPt = localToCanvasArray(client, npc.getLocalLocation(), tile.getPlane());
            }
            addNullable(row, "canvas_point", canvasPt);
            out.add(row);
        }
        return out;
    }

    private static JsonObject buildCombat(Client client, List<JsonObject> recentHitsplats)
    {
        Player local = client.getLocalPlayer();
        List<JsonObject> attackers = new ArrayList<>();
        WorldView view = local != null && local.getWorldView() != null
            ? local.getWorldView()
            : client.getTopLevelWorldView();

        if (local != null && view != null)
        {
            for (NPC npc : view.npcs())
            {
                if (npc == null || npc.getInteracting() != local)
                {
                    continue;
                }
                // Non-combat NPCs (combatLevel <= 0: bankers, quest NPCs, random events) are not combat attackers.
                if (npc.getCombatLevel() <= 0)
                {
                    continue;
                }
                JsonObject atk = new JsonObject();
                atk.addProperty("id", npc.getId());
                atk.addProperty("index", npc.getIndex());
                atk.addProperty("name", sanitizeText(npc.getName()));
                atk.addProperty("combat_level", npc.getCombatLevel());
                NPCComposition atkComp = npc.getTransformedComposition();
                if (atkComp == null)
                {
                    atkComp = npc.getComposition();
                }
                addNpcHealthAndSize(atk, npc, atkComp);
                WorldPoint tile = npc.getWorldLocation();
                if (tile != null)
                {
                    atk.add("tile", triple(tile.getX(), tile.getY(), tile.getPlane()));
                }
                else
                {
                    atk.add("tile", JsonNull.INSTANCE);
                }
                attackers.add(atk);
            }
        }

        int currentTick = client.getTickCount();
        boolean recentHit = false;
        if (recentHitsplats != null)
        {
            for (JsonObject hs : recentHitsplats)
            {
                if (hs != null && hs.has("tick"))
                {
                    int age = currentTick - hs.get("tick").getAsInt();
                    if (age >= 0 && age <= RECENT_HITSPLAT_COMBAT_TICKS)
                    {
                        recentHit = true;
                        break;
                    }
                }
            }
        }

        boolean targetingCombatNpc = local != null
            && local.getInteracting() instanceof NPC
            && ((NPC) local.getInteracting()).getCombatLevel() > 0;
        boolean inCombat = !attackers.isEmpty() || recentHit || targetingCombatNpc;

        int specPct = Math.max(0, Math.min(100, readVarpSafe(client, VARP_SPECIAL_ATTACK_PERCENT) / 10));
        boolean specEnabled = readVarpSafe(client, VARP_SPECIAL_ATTACK_ENABLED) == 1;
        Widget specOrb = visibleWidget(client, ComponentID.MINIMAP_SPEC_ORB);
        if (specOrb == null)
        {
            specOrb = visibleWidget(client, GROUP_MINIMAP_ORBS, 35);
        }
        JsonArray specOrbBox = widgetBoundsArray(specOrb);
        boolean autoRetaliate = readVarpSafe(client, VARP_AUTO_RETALIATE) == 0;
        int autocastSpell = readVarbitSafe(client, VARBIT_AUTOCAST_SPELL);
        JsonArray autocastBoxes = collectAutocastBoxes(client);
        JsonArray autocastPickerSpells = collectAutocastPickerSpells(client);

        return buildCombatObject(inCombat, attackers, recentHitsplats, specPct, specEnabled, specOrbBox, autoRetaliate, autocastSpell, autocastBoxes, autocastPickerSpells);
    }

    static JsonObject buildCombatObject(
        boolean inCombat,
        List<JsonObject> attackers,
        List<JsonObject> recentHitsplats)
    {
        return buildCombatObject(inCombat, attackers, recentHitsplats, 0, false, null, false, 0, new JsonArray(), new JsonArray());
    }

    static JsonObject buildCombatObject(
        boolean inCombat,
        List<JsonObject> attackers,
        List<JsonObject> recentHitsplats,
        int specialAttackPct,
        boolean specialAttackEnabled,
        JsonArray specOrbBox,
        boolean autoRetaliate)
    {
        return buildCombatObject(inCombat, attackers, recentHitsplats, specialAttackPct, specialAttackEnabled, specOrbBox, autoRetaliate, 0, new JsonArray(), new JsonArray());
    }

    static JsonObject buildCombatObject(
        boolean inCombat,
        List<JsonObject> attackers,
        List<JsonObject> recentHitsplats,
        int specialAttackPct,
        boolean specialAttackEnabled,
        JsonArray specOrbBox,
        boolean autoRetaliate,
        int autocastSpell,
        JsonArray autocastBoxes)
    {
        return buildCombatObject(inCombat, attackers, recentHitsplats, specialAttackPct, specialAttackEnabled, specOrbBox, autoRetaliate, autocastSpell, autocastBoxes, new JsonArray());
    }

    static JsonObject buildCombatObject(
        boolean inCombat,
        List<JsonObject> attackers,
        List<JsonObject> recentHitsplats,
        int specialAttackPct,
        boolean specialAttackEnabled,
        JsonArray specOrbBox,
        boolean autoRetaliate,
        int autocastSpell,
        JsonArray autocastBoxes,
        JsonArray autocastPickerSpells)
    {
        JsonObject combat = new JsonObject();
        combat.addProperty("in_combat", inCombat);
        combat.add("attackers", copyJsonList(attackers));
        combat.add("recent_hitsplats", copyJsonList(recentHitsplats));
        combat.addProperty("special_attack_pct", specialAttackPct);
        combat.addProperty("special_attack_enabled", specialAttackEnabled);
        addNullable(combat, "spec_orb_box", specOrbBox);
        combat.addProperty("auto_retaliate", autoRetaliate);
        combat.addProperty("autocast_spell", autocastSpell);
        combat.add("autocast_boxes", autocastBoxes != null ? autocastBoxes : new JsonArray());
        combat.add("autocast_picker_spells", autocastPickerSpells != null ? autocastPickerSpells : new JsonArray());
        return combat;
    }

    private static JsonObject buildWindow(Client client)
    {
        JsonObject win = new JsonObject();
        win.add("canvas_size", pair(client.getCanvasWidth(), client.getCanvasHeight()));
        win.add("viewport", rect(new Rectangle(
            client.getViewportXOffset(),
            client.getViewportYOffset(),
            client.getViewportWidth(),
            client.getViewportHeight()
        )));

        JsonArray originArr = null;
        JsonArray screenOriginArr = null;
        JsonArray windowBoundsArr = null;
        boolean focusOwner = false;
        boolean inputReady = false;
        try
        {
            Canvas canvas = client.getCanvas();
            if (canvas != null)
            {
                focusOwner = canvas.isFocusOwner();
                boolean showing = canvas.isShowing();
                if (showing)
                {
                    try
                    {
                        java.awt.Point screenLoc = canvas.getLocationOnScreen();
                        if (screenLoc != null)
                        {
                            screenOriginArr = pair(screenLoc.x, screenLoc.y);
                        }
                    }
                    catch (Exception ignored)
                    {
                        // IllegalComponentStateException / HeadlessException
                    }
                }
                Window ancestor = SwingUtilities.getWindowAncestor(canvas);
                if (ancestor != null)
                {
                    java.awt.Point origin = SwingUtilities.convertPoint(canvas, 0, 0, ancestor);
                    originArr = pair(origin.x, origin.y);
                    Rectangle bounds = ancestor.getBounds();
                    if (bounds != null)
                    {
                        windowBoundsArr = rect(bounds);
                    }
                    inputReady = showing && focusOwner && ancestor.isActive();
                }
            }
        }
        catch (Exception ignored)
        {
            // Headless or mid-dispose AWT state; leave optional fields null.
        }

        boolean stretched = client.isStretchedEnabled();
        JsonArray stretchedSizeArr = null;
        if (stretched)
        {
            Dimension dim = client.getStretchedDimensions();
            if (dim != null)
            {
                stretchedSizeArr = pair(dim.width, dim.height);
            }
        }

        addNullable(win, "canvas_origin_in_window", originArr);
        addNullable(win, "screen_origin", screenOriginArr);
        addNullable(win, "window_bounds", windowBoundsArr);
        win.addProperty("stretched", stretched);
        addNullable(win, "stretched_size", stretchedSizeArr);
        win.addProperty("focus_owner", focusOwner);
        win.addProperty("input_ready", inputReady);
        win.add("camera_yaw_pitch", pair(client.getCameraYaw(), client.getCameraPitch()));
        return win;
    }

    private static JsonObject serializeNpc(
        Client client,
        NPC npc,
        String npcName,
        WorldPoint npcTile,
        int distance,
        WorldPoint previousTile,
        Rectangle viewport,
        Point pointer)
    {
        JsonObject obj = new JsonObject();
        obj.addProperty("id", npc.getId());
        obj.addProperty("index", npc.getIndex());
        obj.addProperty("name", npcName);
        obj.addProperty("combat_level", npc.getCombatLevel());
        obj.add("tile", triple(npcTile.getX(), npcTile.getY(), npcTile.getPlane()));
        obj.addProperty("distance", distance);
        obj.addProperty("orientation", npc.getCurrentOrientation());

        boolean poseMoving = npc.getPoseAnimation() != npc.getIdlePoseAnimation();
        boolean tileMoved = previousTile != null && !previousTile.equals(npcTile);
        obj.addProperty("is_moving", poseMoving || tileMoved);

        NPCComposition comp = npc.getTransformedComposition();
        if (comp == null)
        {
            comp = npc.getComposition();
        }
        addNpcHealthAndSize(obj, npc, comp);
        obj.add("actions", stringArrayNonNull(comp != null ? comp.getActions() : null));

        Shape hull = npc.getConvexHull();
        JsonArray clickbox = shapeBoundsArray(hull);
        JsonArray canvasPt = null;
        boolean pointerInHull = false;
        if (hull != null)
        {
            canvasPt = interiorPoint(hull, viewport);
            if (pointer != null)
            {
                pointerInHull = hull.contains(pointer.getX(), pointer.getY());
            }
        }
        if (canvasPt == null)
        {
            canvasPt = localToCanvasArray(client, npc.getLocalLocation(), npcTile.getPlane());
        }
        JsonArray hullPoints = computeHullPoints(hull, viewport, canvasPt);
        boolean inViewport = isInViewport(viewport, canvasPt, hullPoints);

        addNullable(obj, "canvas_point", canvasPt);
        addNullable(obj, "clickbox", clickbox);
        obj.add("hull_points", hullPoints);
        obj.addProperty("in_viewport", inViewport);
        obj.addProperty("pointer_in_hull", pointerInHull);
        return obj;
    }

    private static void addNpcHealthAndSize(JsonObject obj, NPC npc, NPCComposition comp)
    {
        int healthRatio = npc.getHealthRatio();
        int healthScale = npc.getHealthScale();
        obj.addProperty("health_ratio", healthRatio);
        obj.addProperty("health_scale", healthScale);
        if (healthRatio >= 0 && healthScale > 0)
        {
            double healthPct = Math.round((1000.0 * healthRatio) / healthScale) / 10.0;
            obj.addProperty("health_pct", healthPct);
        }
        else
        {
            obj.add("health_pct", JsonNull.INSTANCE);
        }
        obj.addProperty("is_dead", npc.isDead());
        int size = (comp != null && comp.getSize() > 0) ? comp.getSize() : 1;
        obj.addProperty("size", size);
    }

    private static void addTileObject(
        Client client,
        TileObject obj,
        WorldPoint playerTile,
        int plane,
        Rectangle viewport,
        Point pointer,
        boolean actionableOnly,
        String nameNeedle,
        int[] tileFilter,
        Set<String> seenObjects,
        List<JsonObject> out)
    {
        if (obj == null)
        {
            return;
        }
        WorldPoint wp = obj.getWorldLocation();
        if (wp == null || !matchesTile(wp, tileFilter))
        {
            return;
        }
        String dedupeKey = obj.getHash() + ":" + obj.getId() + ":" + wp.getX() + "," + wp.getY() + "," + wp.getPlane();
        if (!seenObjects.add(dedupeKey))
        {
            return;
        }

        ObjectComposition def = client.getObjectDefinition(obj.getId());
        if (def != null && def.getImpostorIds() != null)
        {
            ObjectComposition impostor = def.getImpostor();
            if (impostor != null)
            {
                def = impostor;
            }
        }

        String name = def != null ? sanitizeText(def.getName()) : "";
        String[] rawActions = def != null ? def.getActions() : null;
        JsonArray actions = stringArrayNonNull(rawActions);

        // Actionable filter: skip scenery with zero non-blank actions by default.
        if (actionableOnly && actions.size() == 0)
        {
            return;
        }
        if (!actionableOnly && name.isEmpty() && actions.size() == 0)
        {
            return;
        }
        if (!matchesName(name, nameNeedle))
        {
            return;
        }

        JsonObject row = new JsonObject();
        row.addProperty("id", obj.getId());
        row.addProperty("name", name);
        row.add("tile", triple(wp.getX(), wp.getY(), wp.getPlane()));
        row.addProperty("distance", chebyshevDistance(playerTile, wp));
        row.add("actions", actions);
        String lowerName = name.toLowerCase(Locale.ROOT);
        boolean isDoorOrWall = (obj instanceof WallObject)
            || lowerName.contains("door") || lowerName.contains("gate");
        if (isDoorOrWall)
        {
            if (hasActionIgnoreCase(rawActions, "Open"))
            {
                row.addProperty("open_closed", "Open");
            }
            else if (hasActionIgnoreCase(rawActions, "Close"))
            {
                row.addProperty("open_closed", "Close");
            }
        }

        Shape clickShape = obj.getClickbox();
        JsonArray clickbox = shapeBoundsArray(clickShape);
        JsonArray canvasPt = clickShape != null ? interiorPoint(clickShape, viewport) : null;
        boolean pointerInHull = clickShape != null && pointer != null && clickShape.contains(pointer.getX(), pointer.getY());
        if (canvasPt == null)
        {
            canvasPt = localToCanvasArray(client, obj.getLocalLocation(), plane);
        }
        JsonArray hullPoints = computeHullPoints(clickShape, viewport, canvasPt);
        boolean inViewport = isInViewport(viewport, canvasPt, hullPoints);

        addNullable(row, "canvas_point", canvasPt);
        addNullable(row, "clickbox", clickbox);
        row.add("hull_points", hullPoints);
        row.addProperty("in_viewport", inViewport);
        row.addProperty("pointer_in_hull", pointerInHull);
        out.add(row);
    }

    private static void sortByDistanceAndAdd(List<JsonObject> candidates, int limit, JsonArray out)
    {
        candidates.sort(Comparator
            .comparingInt((JsonObject o) -> o.has("distance") ? o.get("distance").getAsInt() : Integer.MAX_VALUE)
            .thenComparingInt(o -> o.has("id") ? o.get("id").getAsInt() : 0)
            .thenComparingInt(o -> o.has("index") ? o.get("index").getAsInt() : 0));
        int count = Math.min(limit, candidates.size());
        for (int i = 0; i < count; i++)
        {
            out.add(candidates.get(i));
        }
    }

    /**
     * Computes 3-5 guaranteed interior sample points strictly inside {@code shape} ({@code shape.contains(x, y)})
     * and clamped inside {@code viewport}: center/centroid + upper-center + up to 3 inward-shrunk vertex points
     * ({@code center + 0.55 * (vertex - center)}). Falls back to {@code [fallbackCanvasPoint]} if hull is null.
     */
    static JsonArray computeHullPoints(Shape shape, Rectangle viewport, JsonArray fallbackCanvasPoint)
    {
        JsonArray result = new JsonArray();
        if (shape == null)
        {
            if (fallbackCanvasPoint != null)
            {
                result.add(fallbackCanvasPoint.deepCopy());
            }
            return result;
        }

        Rectangle bounds = shape.getBounds();
        if (bounds == null || bounds.isEmpty())
        {
            if (fallbackCanvasPoint != null)
            {
                result.add(fallbackCanvasPoint.deepCopy());
            }
            return result;
        }

        Rectangle clipped = (viewport != null && !viewport.isEmpty())
            ? bounds.intersection(viewport)
            : bounds;
        if (clipped.isEmpty())
        {
            return result;
        }

        List<double[]> vertices = extractVertices(shape);
        double cx;
        double cy;
        double minY = clipped.y;

        if (!vertices.isEmpty())
        {
            double sx = 0.0;
            double sy = 0.0;
            double vMinY = Double.POSITIVE_INFINITY;
            for (double[] v : vertices)
            {
                sx += v[0];
                sy += v[1];
                if (v[1] < vMinY)
                {
                    vMinY = v[1];
                }
            }
            cx = sx / vertices.size();
            cy = sy / vertices.size();
            minY = Math.max(clipped.y, vMinY);
        }
        else
        {
            cx = clipped.x + clipped.width / 2.0;
            cy = clipped.y + clipped.height / 2.0;
        }

        Set<Long> seen = new LinkedHashSet<>();
        // 1. Center / centroid (fallback to interiorPoint if centroid lies outside or clipped)
        if (!tryAddInteriorPoint(shape, viewport, (int) Math.round(cx), (int) Math.round(cy), seen, result))
        {
            JsonArray interior = interiorPoint(shape, clipped);
            if (interior != null)
            {
                int ix = interior.get(0).getAsInt();
                int iy = interior.get(1).getAsInt();
                tryAddInteriorPoint(shape, viewport, ix, iy, seen, result);
                cx = ix;
                cy = iy;
            }
        }

        // 2. Upper-center point (helps target tall NPCs/humanoids around torso/head)
        int upperY = (int) Math.round(cy - 0.35 * (cy - minY));
        tryAddInteriorPoint(shape, viewport, (int) Math.round(cx), upperY, seen, result);

        // 3. Up to 3 inward-shrunk samples toward evenly spaced polygon vertices
        int vertexSamplesAdded = 0;
        if (!vertices.isEmpty())
        {
            int n = vertices.size();
            int[] indices = n <= 3
                ? sequentialIndices(n)
                : new int[]{0, n / 3, (2 * n) / 3, n / 6, (5 * n) / 6};
            for (int idx : indices)
            {
                if (vertexSamplesAdded >= 3 || result.size() >= 5)
                {
                    break;
                }
                double[] v = vertices.get(idx % n);
                int px = (int) Math.round(cx + 0.55 * (v[0] - cx));
                int py = (int) Math.round(cy + 0.55 * (v[1] - cy));
                if (tryAddInteriorPoint(shape, viewport, px, py, seen, result))
                {
                    vertexSamplesAdded++;
                    continue;
                }
                int px2 = (int) Math.round(cx + 0.35 * (v[0] - cx));
                int py2 = (int) Math.round(cy + 0.35 * (v[1] - cy));
                if (tryAddInteriorPoint(shape, viewport, px2, py2, seen, result))
                {
                    vertexSamplesAdded++;
                }
            }
        }

        // 4. If narrow/small polygon still has < 3 points, probe interior grid inside clipped bounds
        if (result.size() < 3)
        {
            for (int j = 1; j <= 5 && result.size() < 5; j++)
            {
                for (int i = 1; i <= 5 && result.size() < 5; i++)
                {
                    int x = clipped.x + (clipped.width - 1) * i / 6;
                    int y = clipped.y + (clipped.height - 1) * j / 6;
                    tryAddInteriorPoint(shape, viewport, x, y, seen, result);
                }
            }
        }

        return result;
    }

    private static int[] sequentialIndices(int n)
    {
        int[] out = new int[n];
        for (int i = 0; i < n; i++)
        {
            out[i] = i;
        }
        return out;
    }

    private static List<double[]> extractVertices(Shape shape)
    {
        List<double[]> verts = new ArrayList<>();
        double[] coords = new double[6];
        PathIterator it = shape.getPathIterator(null, 1.0);
        while (!it.isDone())
        {
            int seg = it.currentSegment(coords);
            if (seg == PathIterator.SEG_MOVETO || seg == PathIterator.SEG_LINETO)
            {
                double x = coords[0];
                double y = coords[1];
                if (verts.isEmpty()
                    || Math.hypot(x - verts.get(verts.size() - 1)[0], y - verts.get(verts.size() - 1)[1]) > 0.5)
                {
                    verts.add(new double[]{x, y});
                }
            }
            it.next();
        }
        if (verts.size() > 1)
        {
            double[] first = verts.get(0);
            double[] last = verts.get(verts.size() - 1);
            if (Math.hypot(first[0] - last[0], first[1] - last[1]) <= 0.5)
            {
                verts.remove(verts.size() - 1);
            }
        }
        return verts;
    }

    private static boolean tryAddInteriorPoint(
        Shape shape,
        Rectangle viewport,
        int x,
        int y,
        Set<Long> seen,
        JsonArray out)
    {
        if (out.size() >= 5)
        {
            return false;
        }
        if (viewport != null && !viewport.isEmpty() && !viewport.contains(x, y))
        {
            return false;
        }
        if (!shape.contains(x, y))
        {
            return false;
        }
        long key = (((long) x) << 32) ^ (y & 0xFFFFFFFFL);
        if (!seen.add(key))
        {
            return false;
        }
        out.add(pair(x, y));
        return true;
    }

    static boolean isInViewport(Rectangle viewport, JsonArray canvasPoint, JsonArray hullPoints)
    {
        if (viewport == null || viewport.isEmpty())
        {
            return false;
        }
        if (pointInViewport(viewport, canvasPoint))
        {
            return true;
        }
        if (hullPoints != null)
        {
            for (int i = 0; i < hullPoints.size(); i++)
            {
                if (hullPoints.get(i).isJsonArray()
                    && pointInViewport(viewport, hullPoints.get(i).getAsJsonArray()))
                {
                    return true;
                }
            }
        }
        return false;
    }

    private static boolean pointInViewport(Rectangle viewport, JsonArray pt)
    {
        if (pt == null || pt.size() < 2)
        {
            return false;
        }
        int x = pt.get(0).getAsInt();
        int y = pt.get(1).getAsInt();
        return viewport.contains(x, y);
    }

    private static String resolveItemName(Client client, int itemId)
    {
        try
        {
            ItemComposition comp = client.getItemDefinition(itemId);
            return comp != null ? sanitizeText(comp.getName()) : "";
        }
        catch (Exception ignored)
        {
            return "";
        }
    }

    private static int resolveItemHaPrice(Client client, int itemId)
    {
        try
        {
            ItemComposition comp = client.getItemDefinition(itemId);
            return comp != null ? Math.max(0, comp.getHaPrice()) : 0;
        }
        catch (Exception ignored)
        {
            return 0;
        }
    }

    private static boolean matchesName(String candidate, String lowerNeedle)
    {
        if (lowerNeedle == null || lowerNeedle.isEmpty())
        {
            return true;
        }
        return candidate != null && candidate.toLowerCase(Locale.ROOT).contains(lowerNeedle);
    }

    private static boolean matchesTile(WorldPoint wp, int[] tileFilter)
    {
        if (tileFilter == null)
        {
            return true;
        }
        return wp.getX() == tileFilter[0] && wp.getY() == tileFilter[1] && wp.getPlane() == tileFilter[2];
    }

    private static boolean hasActionIgnoreCase(String[] actions, String expected)
    {
        if (actions == null || expected == null)
        {
            return false;
        }
        for (String a : actions)
        {
            if (a != null && expected.equalsIgnoreCase(sanitizeText(a)))
            {
                return true;
            }
        }
        return false;
    }

    private static boolean isBankOpen(Client client)
    {
        Widget w = visibleWidget(client, ComponentID.BANK_ITEM_CONTAINER);
        if (w != null)
        {
            return true;
        }
        return visibleWidget(client, ComponentID.BANK_CONTAINER) != null;
    }

    private static Widget visibleWidget(Client client, int componentId)
    {
        Widget w = client.getWidget(componentId);
        return (w != null && !w.isHidden()) ? w : null;
    }

    private static Widget visibleWidget(Client client, int groupId, int childId)
    {
        Widget w = client.getWidget(groupId, childId);
        return (w != null && !w.isHidden()) ? w : null;
    }

    private static JsonArray localToCanvasArray(Client client, LocalPoint lp, int plane)
    {
        if (lp == null)
        {
            return null;
        }
        Point pt = Perspective.localToCanvas(client, lp, plane);
        return pt != null ? pair(pt.getX(), pt.getY()) : null;
    }

    private static JsonArray shapeBoundsArray(Shape shape)
    {
        if (shape == null)
        {
            return null;
        }
        Rectangle bounds = shape.getBounds();
        if (bounds == null || bounds.isEmpty())
        {
            return null;
        }
        return rect(bounds);
    }

    static JsonArray interiorPoint(Shape shape, Rectangle viewport)
    {
        if (shape == null || viewport == null)
        {
            return null;
        }
        Rectangle box = shape.getBounds().intersection(viewport);
        if (box.isEmpty())
        {
            return null;
        }
        int cx = box.x + box.width / 2;
        int cy = box.y + box.height / 2;
        if (shape.contains(cx, cy))
        {
            return pair(cx, cy);
        }
        double best = Double.POSITIVE_INFINITY;
        JsonArray found = null;
        for (int j = 1; j <= 5; j++)
        {
            for (int i = 1; i <= 5; i++)
            {
                int x = box.x + (box.width - 1) * i / 6;
                int y = box.y + (box.height - 1) * j / 6;
                double dist = Math.hypot(x - cx, y - cy);
                if (dist < best && shape.contains(x, y))
                {
                    best = dist;
                    found = pair(x, y);
                }
            }
        }
        return found;
    }

    private static JsonObject emptyPlayerObject()
    {
        JsonObject p = new JsonObject();
        p.add("tile", JsonNull.INSTANCE);
        p.addProperty("hp", 0);
        p.addProperty("max_hp", 0);
        p.addProperty("prayer", 0);
        p.addProperty("max_prayer", 0);
        p.addProperty("run_energy", 0.0);
        p.addProperty("is_running", false);
        p.addProperty("animation", -1);
        p.addProperty("is_idle", false);
        p.addProperty("idle_ticks", 0);
        p.add("interacting", JsonNull.INSTANCE);
        p.add("destination", JsonNull.INSTANCE);
        p.add("dest_remaining", JsonNull.INSTANCE);
        p.add("slayer", buildSlayerObject(null));
        return p;
    }

    private static JsonObject emptyMenuObject()
    {
        JsonObject m = new JsonObject();
        m.addProperty("open", false);
        m.add("box", JsonNull.INSTANCE);
        m.add("entries", new JsonArray());
        m.add("first_entry", JsonNull.INSTANCE);
        return m;
    }

    private static JsonObject emptyDialogueObject()
    {
        return buildDialogueObject(false, null, null, Collections.emptyList());
    }

    private static JsonObject emptyInputPromptObject()
    {
        return buildInputPromptObject(false, 0, "", "");
    }

    private static JsonObject emptyWindowObject()
    {
        JsonObject w = new JsonObject();
        w.add("canvas_size", pair(0, 0));
        w.add("viewport", rect(new Rectangle(0, 0, 0, 0)));
        w.add("canvas_origin_in_window", JsonNull.INSTANCE);
        w.add("screen_origin", JsonNull.INSTANCE);
        w.add("window_bounds", JsonNull.INSTANCE);
        w.addProperty("stretched", false);
        w.add("stretched_size", JsonNull.INSTANCE);
        w.addProperty("focus_owner", false);
        w.addProperty("input_ready", false);
        w.add("camera_yaw_pitch", pair(0, 0));
        return w;
    }

    private static JsonArray copyJsonList(List<JsonObject> list)
    {
        JsonArray arr = new JsonArray();
        if (list != null)
        {
            for (JsonObject obj : list)
            {
                if (obj != null)
                {
                    arr.add(obj.deepCopy());
                }
            }
        }
        return arr;
    }

    private static JsonArray stringArrayNonNull(String[] values)
    {
        JsonArray arr = new JsonArray();
        if (values != null)
        {
            for (String v : values)
            {
                if (v != null)
                {
                    String clean = sanitizeText(v);
                    if (!clean.isEmpty())
                    {
                        arr.add(clean);
                    }
                }
            }
        }
        return arr;
    }

    static String sanitizeText(String raw)
    {
        if (raw == null)
        {
            return "";
        }
        return raw.replaceAll("<[^>]+>", "").trim();
    }

    static JsonArray pair(int a, int b)
    {
        JsonArray arr = new JsonArray();
        arr.add(a);
        arr.add(b);
        return arr;
    }

    static JsonArray triple(int a, int b, int c)
    {
        JsonArray arr = new JsonArray();
        arr.add(a);
        arr.add(b);
        arr.add(c);
        return arr;
    }

    static JsonArray rect(Rectangle r)
    {
        JsonArray arr = new JsonArray();
        arr.add(r.x);
        arr.add(r.y);
        arr.add(r.width);
        arr.add(r.height);
        return arr;
    }

    private static void addNullable(JsonObject obj, String key, JsonArray value)
    {
        if (value != null)
        {
            obj.add(key, value);
        }
        else
        {
            obj.add(key, JsonNull.INSTANCE);
        }
    }

    private static int chebyshevDistance(WorldPoint a, WorldPoint b)
    {
        return Math.max(Math.abs(a.getX() - b.getX()), Math.abs(a.getY() - b.getY()));
    }

    private static double roundOneDecimal(double v)
    {
        return Math.round(v * 10.0) / 10.0;
    }
}
