package com.localforecast.mobile;
import android.app.Activity;
import android.content.Intent;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebView;
import androidx.test.platform.app.InstrumentationRegistry;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import org.junit.Test;
import org.junit.runner.RunWith;
import static org.junit.Assert.*;
import com.chaquo.python.Python;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

@RunWith(AndroidJUnit4.class)
public class MobileIntegrationTest {
    private WebView findWeb(View v){
        if(v instanceof WebView)return (WebView)v;
        if(v instanceof ViewGroup){for(int i=0;i<((ViewGroup)v).getChildCount();i++){WebView w=findWeb(((ViewGroup)v).getChildAt(i));if(w!=null)return w;}}
        return null;
    }
    @Test public void opensAndForecastsLocally() throws Exception {
        var instrumentation=InstrumentationRegistry.getInstrumentation();
        var context=instrumentation.getTargetContext();
        Intent intent=new Intent(context,MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        Activity activity=instrumentation.startActivitySync(intent);
        WebView[] web={null};
        for(int i=0;i<120 && web[0]==null;i++){
            Thread.sleep(1000);
            instrumentation.runOnMainSync(()->web[0]=findWeb(activity.getWindow().getDecorView()));
        }
        assertNotNull("App did not open its screen",web[0]);
        Thread.sleep(15000);
        CountDownLatch ready=new CountDownLatch(1);
        String[] dom={null};
        instrumentation.runOnMainSync(()->web[0].evaluateJavascript("JSON.stringify({title:document.title,status:!!document.getElementById('mobile-status'),chart:typeof LightweightCharts,tickers:(document.getElementById('ticker')||document.getElementById('syms')).children.length>10})",value->{dom[0]=value;ready.countDown();}));
        assertTrue(ready.await(10,TimeUnit.SECONDS));
        assertTrue(dom[0],dom[0].contains("true"));
        assertTrue(dom[0],dom[0].contains("object"));
        assertFalse(dom[0],dom[0].contains("false"));
        String result=Python.getInstance().getModule("mobile_probe").callAttr("run").toString();
        assertTrue(result,result.contains("\"finite\": true"));
        android.util.Log.i("ForecastVerification",BuildConfig.FLAVOR+" PASS "+dom[0]+" "+result);
    }
}
