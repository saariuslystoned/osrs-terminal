package co.saari.osrsterminal.rpc;

import net.runelite.client.config.Config;
import net.runelite.client.config.ConfigGroup;
import net.runelite.client.config.ConfigItem;
import net.runelite.client.config.Range;

/**
 * Configuration for the strictly read-only OSRS Terminal localhost RPC/SSE plugin.
 */
@ConfigGroup("osrsterminalrpc")
public interface RuneLiteRpcConfig extends Config
{
    @Range(min = 1024, max = 65525)
    @ConfigItem(
        keyName = "basePort",
        name = "Base Loopback Port",
        description = "Starting 127.0.0.1 port (auto-increments up to +9 if busy for multi-instance)."
    )
    default int basePort()
    {
        return 37800;
    }

    @Range(min = 1, max = 48)
    @ConfigItem(
        keyName = "defaultEntityRadius",
        name = "Default Entity Radius",
        description = "Default tile radius for GET /v1/entities when no radius query parameter is provided."
    )
    default int defaultEntityRadius()
    {
        return 20;
    }

    @Range(min = 1, max = 52)
    @ConfigItem(
        keyName = "defaultCollisionRadius",
        name = "Default Collision Radius",
        description = "Default tile radius for GET /v1/collision when no radius query parameter is provided."
    )
    default int defaultCollisionRadius()
    {
        return 16;
    }

    @ConfigItem(
        keyName = "streamSystemChat",
        name = "Stream System Game Chat",
        description = "Push game/engine/spam system messages to /v1/events (never public, private, friends, or clan chat)."
    )
    default boolean streamSystemChat()
    {
        return true;
    }

    @ConfigItem(
        keyName = "streamVarbits",
        name = "Stream Varbit Diffs",
        description = "Push changed varbit/varp deltas to /v1/events."
    )
    default boolean streamVarbits()
    {
        return true;
    }
}
