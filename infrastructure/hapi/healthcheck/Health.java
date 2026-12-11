import java.net.HttpURLConnection;
import java.net.URI;

/** Container health check for the distroless HAPI image (no shell, curl or wget available). */
public class Health {
    public static void main(String[] args) throws Exception {
        HttpURLConnection c = (HttpURLConnection) URI.create(args[0]).toURL().openConnection();
        c.setConnectTimeout(3000);
        c.setReadTimeout(5000);
        System.exit(c.getResponseCode() == 200 ? 0 : 1);
    }
}
