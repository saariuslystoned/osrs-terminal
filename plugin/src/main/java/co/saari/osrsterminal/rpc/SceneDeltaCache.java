package co.saari.osrsterminal.rpc;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.runelite.api.NPC;
import net.runelite.api.Tile;
import net.runelite.api.TileItem;
import net.runelite.api.TileObject;
import net.runelite.api.coords.WorldPoint;

/**
 * Incremental event-driven cache of live scene objects, ground items, and NPCs.
 *
 * <p>Eliminates O(104x104) full-scene tile scans on {@code GET /v1/entities} by maintaining
 * active objects, ground items, and NPCs via RuneLite {@code EventBus} spawn/despawn deltas.
 * All calls occur on the RuneLite {@code ClientThread}.</p>
 */
public final class SceneDeltaCache
{
    public static final class GroundItemEntry
    {
        private final Tile tile;
        private final TileItem item;
        private int quantity;

        public GroundItemEntry(Tile tile, TileItem item, int quantity)
        {
            this.tile = tile;
            this.item = item;
            this.quantity = quantity;
        }

        public Tile getTile()
        {
            return tile;
        }

        public TileItem getItem()
        {
            return item;
        }

        public int getQuantity()
        {
            return quantity;
        }

        void setQuantity(int quantity)
        {
            this.quantity = quantity;
        }
    }

    private final Map<String, TileObject> tileObjects = new LinkedHashMap<>();
    private final Map<WorldPoint, List<GroundItemEntry>> groundItemsByTile = new LinkedHashMap<>();
    private final Map<Integer, NPC> npcsByIndex = new HashMap<>();

    public void addObject(String kind, Tile tile, TileObject obj)
    {
        if (obj == null)
        {
            return;
        }
        String key = objectKey(kind, tile, obj);
        if (key != null)
        {
            tileObjects.put(key, obj);
        }
    }

    public void removeObject(String kind, Tile tile, TileObject obj)
    {
        if (obj == null)
        {
            return;
        }
        String key = objectKey(kind, tile, obj);
        if (key != null)
        {
            tileObjects.remove(key);
        }
    }

    public void addGroundItem(Tile tile, TileItem item)
    {
        if (tile == null || item == null || item.getId() < 0)
        {
            return;
        }
        WorldPoint wp = tile.getWorldLocation();
        if (wp == null)
        {
            return;
        }
        List<GroundItemEntry> list = groundItemsByTile.computeIfAbsent(wp, k -> new ArrayList<>());
        list.add(new GroundItemEntry(tile, item, item.getQuantity()));
    }

    public void removeGroundItem(Tile tile, TileItem item)
    {
        if (tile == null || item == null)
        {
            return;
        }
        WorldPoint wp = tile.getWorldLocation();
        if (wp == null)
        {
            return;
        }
        List<GroundItemEntry> list = groundItemsByTile.get(wp);
        if (list == null)
        {
            return;
        }
        boolean removed = false;
        Iterator<GroundItemEntry> it = list.iterator();
        while (it.hasNext())
        {
            GroundItemEntry entry = it.next();
            if (entry.getItem() == item)
            {
                it.remove();
                removed = true;
                break;
            }
        }
        if (!removed)
        {
            // Fallback match by item ID + quantity if instance differs.
            it = list.iterator();
            while (it.hasNext())
            {
                GroundItemEntry entry = it.next();
                if (entry.getItem().getId() == item.getId() && entry.getQuantity() == item.getQuantity())
                {
                    it.remove();
                    break;
                }
            }
        }
        if (list.isEmpty())
        {
            groundItemsByTile.remove(wp);
        }
    }

    public void updateGroundItemQuantity(Tile tile, TileItem item, int newQuantity)
    {
        if (tile == null || item == null)
        {
            return;
        }
        WorldPoint wp = tile.getWorldLocation();
        if (wp == null)
        {
            return;
        }
        List<GroundItemEntry> list = groundItemsByTile.get(wp);
        if (list == null)
        {
            if (newQuantity > 0)
            {
                List<GroundItemEntry> created = new ArrayList<>();
                created.add(new GroundItemEntry(tile, item, newQuantity));
                groundItemsByTile.put(wp, created);
            }
            return;
        }
        // Pass 1: exact object identity match across the whole list so distinct same-ID stacks
        // on the same tile can never intercept each other's quantity updates.
        for (GroundItemEntry entry : list)
        {
            if (entry.getItem() == item)
            {
                applyGroundItemQuantityUpdate(wp, list, entry, newQuantity);
                return;
            }
        }
        // Pass 2: fallback by item ID ONLY when the match on this tile is unambiguous.
        GroundItemEntry idMatch = null;
        int idMatchCount = 0;
        for (GroundItemEntry entry : list)
        {
            if (entry.getItem().getId() == item.getId())
            {
                idMatch = entry;
                idMatchCount++;
            }
        }
        if (idMatchCount == 1 && idMatch != null)
        {
            applyGroundItemQuantityUpdate(wp, list, idMatch, newQuantity);
            return;
        }
        if (newQuantity > 0)
        {
            list.add(new GroundItemEntry(tile, item, newQuantity));
        }
    }

    private void applyGroundItemQuantityUpdate(
        WorldPoint wp,
        List<GroundItemEntry> list,
        GroundItemEntry entry,
        int newQuantity)
    {
        if (newQuantity <= 0)
        {
            list.remove(entry);
            if (list.isEmpty())
            {
                groundItemsByTile.remove(wp);
            }
        }
        else
        {
            entry.setQuantity(newQuantity);
        }
    }

    public void addNpc(NPC npc)
    {
        if (npc == null)
        {
            return;
        }
        npcsByIndex.put(npc.getIndex(), npc);
    }

    public void removeNpc(NPC npc)
    {
        if (npc == null)
        {
            return;
        }
        NPC existing = npcsByIndex.get(npc.getIndex());
        if (existing == npc)
        {
            npcsByIndex.remove(npc.getIndex());
        }
    }

    public void clear()
    {
        tileObjects.clear();
        groundItemsByTile.clear();
        npcsByIndex.clear();
    }

    public boolean hasEntries()
    {
        return !tileObjects.isEmpty() || !groundItemsByTile.isEmpty() || !npcsByIndex.isEmpty();
    }

    public Collection<TileObject> getObjects()
    {
        return Collections.unmodifiableCollection(tileObjects.values());
    }

    public Map<WorldPoint, List<GroundItemEntry>> getGroundItems()
    {
        return Collections.unmodifiableMap(groundItemsByTile);
    }

    public Collection<NPC> getNpcs()
    {
        return Collections.unmodifiableCollection(npcsByIndex.values());
    }

    public int getObjectCount()
    {
        return tileObjects.size();
    }

    public int getGroundItemTileCount()
    {
        return groundItemsByTile.size();
    }

    public int getNpcCount()
    {
        return npcsByIndex.size();
    }

    private static String objectKey(String kind, Tile tile, TileObject obj)
    {
        WorldPoint wp = obj.getWorldLocation();
        if (wp == null && tile != null)
        {
            wp = tile.getWorldLocation();
        }
        if (wp == null)
        {
            return null;
        }
        String prefix = kind != null ? kind : "obj";
        return prefix + ":" + obj.getHash() + ":" + obj.getId() + ":" + wp.getX() + "," + wp.getY() + "," + wp.getPlane();
    }
}
