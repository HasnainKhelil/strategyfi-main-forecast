package com.localforecast.mobile;

import android.app.*;
import android.os.*;
import android.content.*;
import android.net.Uri;
import android.graphics.Color;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import com.chaquo.python.*;
import com.chaquo.python.android.AndroidPlatform;
import java.io.*;
import java.util.*;

public class MainActivity extends Activity {
    private WebView web;
    private String origin;
    private ValueCallback<Uri[]> upload;
    private byte[] download;
    private boolean choosingFile=false;
    private boolean background=false;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private final Runnable idleStop=()->{if(background&&!choosingFile) android.os.Process.killProcess(android.os.Process.myPid());};

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setStatusBarColor(Color.rgb(14,17,23));
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        TextView loading=new TextView(this);
        loading.setText("Preparing "+getString(com.localforecast.mobile.R.string.app_name)+"…\n\nFirst launch unpacks the forecasting model.\nNo computer is needed.");
        loading.setTextSize(19); loading.setPadding(28,70,28,20); setContentView(loading);
        new Thread(()->{
            try {
                OrtBridge.initialize(getApplicationContext());
                if(!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
                List<PyObject> info=Python.getInstance().getModule("mobile_server").callAttr("start",getFilesDir().getPath()).asList();
                origin="http://127.0.0.1:"+info.get(0).toString();
                String token=info.get(1).toString();
                runOnUiThread(()->showApp(token));
            } catch(Throwable e) { android.util.Log.e("Forecast","Startup failed",e); runOnUiThread(()->loading.setText("Could not start the app.\n\n"+e.toString()+"\n\nClose and reopen it to try again.")); }
        },"Forecast startup").start();
    }
    private void showApp(String token) {
        if(isFinishing()||isDestroyed()) return;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        web=new WebView(this);
        web.setBackgroundColor(Color.rgb(14,17,23));
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setSupportMultipleWindows(false);
        web.addJavascriptInterface(new Files(),"MobileFiles");
        web.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req) {
                Uri u=req.getUrl();
                if(u.toString().startsWith(origin+"/"))return false;
                if("https".equals(u.getScheme())) {
                    try{startActivity(new Intent(Intent.ACTION_VIEW,u));}catch(ActivityNotFoundException ignored){}
                }
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient(){
            @Override public boolean onShowFileChooser(WebView view,ValueCallback<Uri[]> cb,FileChooserParams params){
                if(upload!=null)upload.onReceiveValue(null);upload=cb;
                choosingFile=true;
                Intent intent=new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE);
                startActivityForResult(intent,10);return true;
            }
        });
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
        CookieManager.getInstance().setCookie(origin,"forecast_session="+token+"; Path=/; HttpOnly; SameSite=Strict",ok->{
            setContentView(web);web.loadUrl(origin+"/");
        });
    }
    public class Files {
        @JavascriptInterface public void busy(boolean value){
            runOnUiThread(()->{if(value)getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);});
        }
        @JavascriptInterface public void save(String name,String base64){
            if(base64.length()>16*1024*1024)return;
            byte[] bytes;
            try{bytes=android.util.Base64.decode(base64,android.util.Base64.DEFAULT);}catch(IllegalArgumentException e){return;}
            runOnUiThread(()->{
                if(choosingFile)return;
                download=bytes;choosingFile=true;
                String safe=name.replaceAll("[^A-Za-z0-9._-]","_");
                startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType(safe.endsWith(".csv")?"text/csv":"application/json").putExtra(Intent.EXTRA_TITLE,safe),11);
            });
        }
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);choosingFile=false;
        if(request==10&&upload!=null){upload.onReceiveValue(result==RESULT_OK&&data!=null?new Uri[]{data.getData()}:null);upload=null;}
        if(request==11&&download!=null){
            if(result==RESULT_OK&&data!=null){try(OutputStream out=getContentResolver().openOutputStream(data.getData())){out.write(download);Toast.makeText(this,"Saved",Toast.LENGTH_SHORT).show();}catch(IOException e){Toast.makeText(this,"Could not save file",Toast.LENGTH_LONG).show();}}
            download=null;
        }
    }
    @Override public void onBackPressed(){new AlertDialog.Builder(this).setMessage("Close the app and stop any forecast?").setPositiveButton("Close",(d,w)->finish()).setNegativeButton("Stay",null).show();}
    @Override protected void onStart(){super.onStart();background=false;handler.removeCallbacks(idleStop);}
    @Override protected void onStop(){super.onStop();background=true;handler.postDelayed(idleStop,30000);}
    @Override protected void onDestroy(){
        if(web!=null){web.removeJavascriptInterface("MobileFiles");web.destroy();}
        super.onDestroy();
        if(isFinishing()) android.os.Process.killProcess(android.os.Process.myPid());
    }
}
