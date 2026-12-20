package co.saari.osrsterminal.rpc;

import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import net.runelite.client.RuneLite;
import net.runelite.client.externalplugins.ExternalPluginManager;

/**
 * Isolated developer-mode launcher for {@link RuneLiteRpcPlugin}.
 *
 * <p>Boots RuneLite with a null launcher version, {@code --developer-mode}, and an isolated
 * profile directory so it never collides with a standard RuneLite installation.</p>
 */
public final class DevelopmentLauncher
{
    private DevelopmentLauncher()
    {
    }

    public static void main(String[] args) throws Exception
    {
        Path profile = Paths.get(
            System.getProperty("user.home"),
            "Library",
            "Application Support",
            "FreeRunescape",
            "RuneLite Development"
        );
        System.clearProperty("runelite.launcher.version");
        System.setProperty("user.home", profile.toString());

        @SuppressWarnings("unchecked")
        Class<? extends net.runelite.client.plugins.Plugin>[] builtins =
            new Class[]{RuneLiteRpcPlugin.class};
        ExternalPluginManager.loadBuiltin(builtins);

        List<String> launchArgs = new ArrayList<>();
        launchArgs.add("--developer-mode");
        launchArgs.add("--disable-telemetry");
        if (args != null)
        {
            Collections.addAll(launchArgs, args);
        }
        RuneLite.main(launchArgs.toArray(new String[0]));
    }
}
